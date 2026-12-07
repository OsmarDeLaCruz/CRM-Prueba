"""djangom.embudo: vistas (página, htmx y JSON), tablero sobre djangom.tablero, alcance «solo mis oportunidades»,
sección del contacto, exportar e importar.

Portadas: de Creativo, que lo ajeno responde 404 y no 403; de cimejal, que soltar en «perdida» no cierra sin el
motivo: el tablero abre el diálogo del motivo (`Columna.pide`) y sin él responde los errores por campo.
"""

import io
from datetime import date
from decimal import Decimal

import openpyxl
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse

from djangom.auditoria import historial
from djangom.embudo import servicios
from djangom.embudo.models import Oportunidad
from djangom.importar.vistas import CARPETA
from tests.busqueda_base import BusquedaNormalizada
from tests.embudo_base import AJUSTES, FETCH, HTMX, Base

MOVER = "/oportunidades/mover/"


class TableroTest(Base):
    def setUp(self):
        self.o = self.crear("Tarjeta uno", responsable=self.vendedor, cierre_estimado=date(2026, 1, 5))

    def mover(self, etapa, desde=None, **extra):
        datos = {"objeto": self.o.pk, "columna": str(etapa.pk), "desde": str((desde or self.e["Nueva"]).pk)}
        datos |= {k: extra.pop(k) for k in list(extra) if k.startswith("perder-")}
        return self.client.post(MOVER, datos, **extra)

    def test_pagina_con_tarjetas_y_filtro_por_responsable(self):
        self.crear("Tarjeta ajena", responsable=self.otro_vendedor)
        self.client.force_login(self.vendedor)
        r = self.client.get(reverse("djangom_embudo:tablero"))
        self.assertContains(r, "Tarjeta uno")
        self.assertContains(r, "Tarjeta ajena")
        self.assertContains(r, "atrasada")
        self.assertContains(r, 'data-dm-mover-url="/oportunidades/mover/"')
        # La perdida pide el motivo en su diálogo; las demás etapas no.
        self.assertContains(r, f'data-dm-pide="{self.e["Perdida"].pk}"')
        self.assertContains(r, 'name="perder-motivo"')
        self.assertContains(r, "data-dm-pide=", count=1)
        # Lo de la tarjeta: monto, días en la etapa y la siguiente actividad.
        self.assertContains(r, "en la etapa")
        self.assertContains(r, "Sin actividad pendiente")
        self.assertContains(r, 'aria-current="page">Tablero</a>')
        self.assertContains(r, "Nueva oportunidad")
        r = self.client.get(reverse("djangom_embudo:tablero"), {"responsable": "yo"})
        self.assertNotContains(r, "Tarjeta ajena")
        self.assertContains(r, '<option value="yo" selected>Las mías</option>', html=True)
        self.assertContains(r, f'<option value="{self.otro_vendedor.pk}">Carla Ruiz</option>', html=True)

    def test_mover_permitido_negado_y_sin_permiso(self):
        self.client.force_login(self.vendedor)
        r = self.mover(self.e["Calificada"], **FETCH)
        self.assertEqual(r.json()["columna"], str(self.e["Calificada"].pk))
        self.o.refresh_from_db()
        self.assertEqual(self.o.etapa, self.e["Calificada"])
        self.assertEqual(historial(self.o).first().estado_valor, str(self.e["Calificada"].pk))
        r = self.mover(self.e["Perdida"], desde=self.e["Calificada"], **FETCH)
        self.assertEqual((r.status_code, r.json()["ok"]), (400, False))
        self.assertEqual(list(r.json()["errores"]), ["perder-motivo"])
        self.o.refresh_from_db()
        self.assertEqual(self.o.etapa, self.e["Calificada"])
        datos = {"perder-motivo": self.precio.pk, "perder-nota": "Otra opción"}
        r = self.mover(self.e["Perdida"], desde=self.e["Calificada"], **datos, **FETCH)
        self.assertEqual(r.json()["mensaje"], "«Tarjeta uno» quedó como perdida.")
        self.o.refresh_from_db()
        self.assertEqual(
            (self.o.etapa, self.o.motivo_perdida, self.o.nota_perdida), (self.e["Perdida"], self.precio, "Otra opción")
        )
        servicios.reabrir(self.o, self.vendedor, self.e["Calificada"])
        r = self.mover(self.e["Ganada"], desde=self.e["Nueva"], **FETCH)
        self.assertEqual(r.status_code, 409)  # ya no estaba en Nueva
        self.client.force_login(self.consulta)
        self.assertEqual(self.mover(self.e["Ganada"], desde=self.e["Calificada"], **FETCH).status_code, 403)

    def test_ganar_desde_el_tablero_y_cerradas_del_mes(self):
        self.client.force_login(self.vendedor)
        r = self.mover(self.e["Ganada"], **FETCH)
        self.assertIn("se ganó", r.json()["mensaje"])
        vieja = self.crear("Ganada vieja", etapa=self.e["Ganada"], fecha_cierre=date(2020, 1, 1))
        r = self.client.get(reverse("djangom_embudo:tablero"))
        self.assertContains(r, "Tarjeta uno")
        self.assertNotContains(r, vieja.titulo)


@override_settings(DJANGOM={**AJUSTES, "EMBUDO_ALCANCE_POR_RESPONSABLE": True})
class AlcanceTest(Base):
    def test_solo_mis_oportunidades(self):
        mia = self.crear("Mía", responsable=self.vendedor)
        ajena = self.crear("Ajena", responsable=self.otro_vendedor)
        self.client.force_login(self.vendedor)
        r = self.client.get(reverse("djangom_embudo:lista"), **FETCH)
        self.assertEqual([o["id"] for o in r.json()["resultados"]], [mia.pk])
        self.assertEqual(self.client.get(reverse("djangom_embudo:detalle", args=[ajena.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("djangom_embudo:ganar", args=[ajena.pk])).status_code, 404)
        datos = {"objeto": ajena.pk, "columna": str(self.e["Calificada"].pk), "desde": str(self.e["Nueva"].pk)}
        self.assertEqual(self.client.post(MOVER, datos, **FETCH).status_code, 404)
        self.assertNotContains(self.client.get(reverse("djangom_embudo:tablero")), "Ajena")
        self.client.force_login(self.jefe)  # administrar ve todas
        self.assertEqual(self.client.get(reverse("djangom_embudo:lista"), **FETCH).json()["total"], 2)


class ListaTest(Base):
    def setUp(self):
        self.a = self.crear("Bombas de agua", cierre_estimado=date(2026, 3, 10), responsable=self.vendedor)
        self.b = self.crear("Tableros eléctricos", cierre_estimado=date(2026, 5, 10), contacto=self.otro_cliente)
        self.c = self.crear("Perdida vieja", etapa=self.e["Perdida"], motivo_perdida=self.precio,
                            fecha_cierre=date(2026, 3, 2))  # fmt: skip

    def test_pagina_htmx_json_y_filtros(self):
        self.client.force_login(self.consulta)
        url = reverse("djangom_embudo:lista")
        r = self.client.get(url)
        self.assertContains(r, "Bombas de agua")
        self.assertNotContains(r, "Perdida vieja")  # por defecto, las abiertas
        self.assertTemplateUsed(self.client.get(url, **HTMX), "djangom/embudo/_resultados.html")
        r = self.client.get(url, {"q": "electricos"}, **FETCH)
        self.assertEqual([o["titulo"] for o in r.json()["resultados"]], ["Tableros eléctricos"])
        marzo = {"estado": "todas", "cierre_periodo": "mes", "cierre_mes": "3", "cierre_anio": "2026"}
        r = self.client.get(url, marzo, **FETCH)
        self.assertEqual({o["titulo"] for o in r.json()["resultados"]}, {"Bombas de agua", "Perdida vieja"})
        r = self.client.get(url, {"responsable": "yo"}, **FETCH)
        self.assertEqual(r.json()["total"], 0)  # consulta no es responsable de ninguna
        r = self.client.get(url, {"estado": "perdidas"}, **FETCH)
        self.assertEqual(r.json()["resultados"][0]["probabilidad"], 0)
        self.assertContains(self.client.get(url, marzo), "Cualquier fecha")

    def test_sin_rol_y_anonimo(self):
        url = reverse("djangom_embudo:lista")
        self.assertEqual(self.client.get(url).status_code, 302)
        self.client.force_login(self.sin_rol)
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_exportar(self):
        self.client.force_login(self.consulta)
        r = self.client.get(reverse("djangom_embudo:exportar"), {"estado": "todas"})
        self.assertEqual(r.status_code, 200)
        hoja = openpyxl.load_workbook(io.BytesIO(r.content))["Oportunidades"]
        filas = [f for f in hoja.iter_rows(values_only=True) if f and f[0]]
        encabezado = next(i for i, f in enumerate(filas) if f[0] == "Oportunidad")
        datos = {f[0]: f for f in filas[encabezado + 1 :]}
        self.assertEqual(set(datos), {"Bombas de agua", "Tableros eléctricos", "Perdida vieja"})
        bombas = datos["Bombas de agua"]
        self.assertEqual((bombas[3], bombas[5], bombas[6]), (10000, 0.1, 1000))


class DetalleTest(Base):
    def setUp(self):
        self.o = self.crear("Compresor", responsable=self.vendedor)
        self.url = reverse("djangom_embudo:detalle", args=[self.o.pk])

    def test_detalle_con_linea_actividades_y_documentos(self):
        servicios.mover(self.o, self.e["Calificada"], self.vendedor)
        self.client.force_login(self.vendedor)
        r = self.client.get(self.url)
        self.assertContains(r, "Compresor")
        self.assertContains(r, 'aria-current="step"')
        self.assertContains(r, "Perder «Compresor»")
        self.assertContains(r, "dm-actividades-objeto")
        self.assertContains(r, "Historial")
        self.assertNotContains(r, "Crear cotización")

    def test_perder_ganar_reabrir_y_mover(self):
        self.client.force_login(self.vendedor)
        r = self.client.post(reverse("djangom_embudo:perder", args=[self.o.pk]), {"perder-nota": "x"}, **FETCH)
        self.assertEqual(r.status_code, 400)
        self.assertIn("perder-motivo", r.json()["errores"])
        datos = {"perder-motivo": self.precio.pk, "perder-nota": "Más barato con otro"}
        r = self.client.post(reverse("djangom_embudo:perder", args=[self.o.pk]), datos, **FETCH)
        self.assertTrue(r.json()["ok"])
        self.o.refresh_from_db()
        self.assertEqual((self.o.etapa, self.o.nota_perdida), (self.e["Perdida"], "Más barato con otro"))
        r = self.client.post(reverse("djangom_embudo:reabrir", args=[self.o.pk]), {"etapa": self.e["Negociación"].pk})
        self.assertRedirects(r, self.url, fetch_redirect_response=False)
        r = self.client.post(reverse("djangom_embudo:mover", args=[self.o.pk]), {"etapa": self.e["Negociación"].pk},
                             **FETCH)  # fmt: skip
        self.assertIn("ya estaba", r.json()["error"])
        r = self.client.post(reverse("djangom_embudo:mover", args=[self.o.pk]), {"etapa": self.e["Calificada"].pk},
                             **FETCH)  # fmt: skip
        self.assertEqual(r.json()["etapa"], self.e["Calificada"].pk)
        self.client.post(reverse("djangom_embudo:ganar", args=[self.o.pk]))
        self.o.refresh_from_db()
        self.assertTrue(self.o.etapa.ganada)
        self.client.force_login(self.consulta)
        self.assertEqual(self.client.post(reverse("djangom_embudo:reabrir", args=[self.o.pk])).status_code, 403)

    def test_crear_cotizacion_configurada(self):
        self.client.force_login(self.vendedor)
        with self.settings(DJANGOM={**AJUSTES, "EMBUDO_CREAR_DOCUMENTO": "tests.test_embudo.crear_encargo"}):
            self.assertContains(self.client.get(self.url), "Crear cotización")
            r = self.client.post(reverse("djangom_embudo:crear_documento", args=[self.o.pk]), **FETCH)
        self.assertTrue(r.json()["ok"])
        self.o.refresh_from_db()
        self.assertEqual(str(self.o.documento), "Cotización de Compresor")
        r = self.client.post(reverse("djangom_embudo:crear_documento", args=[self.o.pk]), **FETCH)
        self.assertEqual(r.status_code, 400)  # sin configurar


class AltaTest(Base):
    def test_pagina_alta_y_edicion(self):
        self.client.force_login(self.vendedor)
        url = reverse("djangom_embudo:nueva")
        self.assertContains(self.client.get(url), "Nueva oportunidad")
        r = self.client.post(url, {"titulo": "", "contacto": self.cliente.pk, "monto": "5", "moneda": "MXN",
                                   "etapa": self.e["Nueva"].pk})  # fmt: skip
        self.assertEqual(r.status_code, 422)
        datos = {
            "titulo": "Línea de empaque", "contacto": self.cliente.pk, "monto": "120000", "moneda": "MXN",
            "etapa": self.e["Calificada"].pk, "probabilidad": "", "cierre_estimado": "2026-12-15",
            "responsable": self.vendedor.pk, "origen": "sitio",
        }  # fmt: skip
        r = self.client.post(url, datos)
        o = Oportunidad.objects.get(titulo="Línea de empaque")
        self.assertRedirects(r, reverse("djangom_embudo:detalle", args=[o.pk]), fetch_redirect_response=False)
        self.assertEqual((o.etapa, o.probabilidad_efectiva, o.monto), (self.e["Calificada"], 25, Decimal("120000")))
        editar = reverse("djangom_embudo:editar", args=[o.pk])
        self.assertNotContains(self.client.get(editar), 'name="etapa"')  # la etapa cambia con mover
        r = self.client.post(editar, {**datos, "probabilidad": "70"}, **FETCH)
        self.assertTrue(r.json()["ok"])
        o.refresh_from_db()
        self.assertEqual((o.probabilidad_efectiva, o.etapa), (70, self.e["Calificada"]))

    def test_dialogo_desde_el_contacto(self):
        self.crear("Ya existente")
        self.client.force_login(self.vendedor)
        detalle = reverse("djangom_contactos:detalle", args=[self.cliente.pk])
        r = self.client.get(detalle, {"pestana": "oportunidades"})
        self.assertContains(r, "seccion-oportunidades")
        self.assertContains(r, "Ya existente")
        self.assertContains(r, 'id="dm-dialogo-oportunidad"')
        url = f"{reverse('djangom_embudo:nueva')}?contacto={self.cliente.pk}"
        base = {"dialogo": "1", "contacto_fijo": self.cliente.pk, "opo-contacto": self.cliente.pk,
                "opo-moneda": "MXN", "opo-etapa": self.e["Nueva"].pk, "opo-monto": "900"}  # fmt: skip
        r = self.client.post(url, base, **FETCH)
        self.assertEqual(r.status_code, 400)
        self.assertIn("opo-titulo", r.json()["errores"])
        r = self.client.post(url, {**base, "opo-titulo": "Refacciones"}, **FETCH)
        self.assertTrue(r.json()["ok"])
        self.assertEqual(Oportunidad.objects.get(titulo="Refacciones").contacto, self.cliente)
        self.client.force_login(self.sin_rol)
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_contacto_ajeno_no_se_ofrece(self):
        self.client.force_login(self.consulta)
        r = self.client.get(reverse("djangom_contactos:detalle", args=[self.cliente.pk]), {"pestana": "oportunidades"})
        self.assertContains(r, "seccion-oportunidades")
        self.assertNotContains(r, 'id="dm-dialogo-oportunidad"')  # consulta no edita


class IndicadoresTest(Base):
    def test_pagina_con_graficas(self):
        o = self.crear("Uno", etapa=self.e["Calificada"], cierre_estimado=date.today())
        servicios.ganar(o, self.jefe)
        self.crear("Dos", etapa=self.e["Negociación"], cierre_estimado=date.today())
        self.client.force_login(self.consulta)
        r = self.client.get(reverse("djangom_embudo:indicadores"))
        self.assertContains(r, "Pronóstico por mes de cierre")
        self.assertIn(b"<svg", r.content)
        self.assertContains(r, "Abiertas por etapa, hoy")
        self.assertContains(r, "Motivos de pérdida")
        r = self.client.get(reverse("djangom_embudo:indicadores"), {"periodo": "anio", "anio": "2020", "moneda": "USD"})
        self.assertContains(r, "No se creó ninguna oportunidad")


def libro(filas) -> SimpleUploadedFile:
    wb = openpyxl.Workbook()
    hoja = wb.active
    hoja.append(
        ["Oportunidad", "Contacto", "Etapa", "Monto", "Probabilidad", "Cierre estimado", "Motivo", "Responsable"]
    )
    for fila in filas:
        hoja.append(fila)
    buf = io.BytesIO()
    wb.save(buf)
    return SimpleUploadedFile("oportunidades.xlsx", buf.getvalue())


class ImportarTest(Base):
    def tearDown(self):
        _, archivos = default_storage.listdir(CARPETA)
        for nombre in archivos:
            default_storage.delete(f"{CARPETA}/{nombre}")

    def importar(self, filas):
        url = reverse("djangom_embudo:importar")
        r = self.client.post(url, {"accion": "revisar", "archivo": libro(filas)})
        if "token" not in (r.context or {}):
            return r
        return self.client.post(url, {"accion": "confirmar", "token": r.context["token"]})

    def test_pide_administrar(self):
        self.client.force_login(self.vendedor)
        self.assertEqual(self.client.get(reverse("djangom_embudo:importar")).status_code, 403)

    def test_importa_por_nombres_sin_acentos(self):
        self.client.force_login(self.jefe)
        r = self.importar([
            ["Bombas", "cliente norte", "propuesta enviada", 15000, None, date(2026, 11, 30), None, "vendedor"],
            ["Válvulas", "CLIENTE SUR", None, "2,500.50", 80, None, None, "Beto Ventas"],
            ["Perdida histórica", "Cliente Norte", "Perdida", 100, None, None, "precio", None],
        ])  # fmt: skip
        self.assertEqual(r.status_code, 302)
        bombas = Oportunidad.objects.get(titulo="Bombas")
        self.assertEqual((bombas.contacto, bombas.etapa, bombas.responsable), (self.cliente, self.e["Propuesta enviada"],
                         self.vendedor))  # fmt: skip
        valvulas = Oportunidad.objects.get(titulo="Válvulas")
        self.assertEqual((valvulas.etapa, valvulas.monto, valvulas.probabilidad_efectiva),
                         (self.e["Nueva"], Decimal("2500.50"), 80))  # fmt: skip
        self.assertEqual(Oportunidad.objects.get(titulo="Perdida histórica").motivo_perdida, self.precio)
        self.assertEqual(historial(bombas).get().origen, "importar")

    def test_errores_por_celda_y_no_entra_nada(self):
        self.client.force_login(self.jefe)
        r = self.importar([
            ["Uno", "Nadie", None, 10, None, None, None, None],
            ["Dos", "Cliente Norte", "Perdida", 10, None, None, None, None],
            ["Tres", "Cliente Norte", "Nueva", 10, 150, None, None, None],
        ])  # fmt: skip
        self.assertContains(r, "No hay un contacto activo llamado «Nadie»", status_code=r.status_code)
        self.assertContains(r, "necesita su motivo", status_code=r.status_code)
        self.assertContains(r, "150", status_code=r.status_code)
        self.assertEqual(Oportunidad.objects.count(), 0)


class BusquedaNormalizadaTest(BusquedaNormalizada, Base):
    """Banco de carga 2026-10-31: la lista de oportunidades recalculaba título, notas y el nombre del contacto sin
    acentos en cada fila. Ahora busca en Oportunidad.busqueda y en «contacto__busqueda_nombre» (consejo 2026-10-31:
    «contacto__busqueda» trae RFC y correo)."""

    def test_mismos_resultados_y_sin_calculo_por_fila(self):
        from djangom.embudo.consultas import CAMPOS_BUSQUEDA, filtrar

        una = self.crear("Grúa para almacén", notas="Llamar en diciembre")
        otra = self.crear("Montacargas", contacto=self.otro_cliente)
        antes = ["titulo", "contacto__nombre", "contacto__nombre_comercial", "notas"]
        consultas = ["GRUA", "almacen norte", "diciembre", "montacargas sur", "montacargas norte", "cliente", "x"]
        self.assertMismosResultados(Oportunidad.objects.all(), antes, CAMPOS_BUSQUEDA, consultas)
        self.assertEqual(list(filtrar(self.jefe, {"q": "grúa DICIEMBRE norte", "estado": "todas"})[0]), [una])
        self.assertEqual(list(filtrar(self.jefe, {"q": "sur", "estado": "todas"})[0]), [otra])
        self.assertSinCalculoPorFila(filtrar(self.jefe, {"q": "grua", "estado": "todas"})[0])

    def test_no_encuentra_por_rfc_ni_correo_del_contacto(self):
        """Consejo 2026-10-31: la visibilidad de oportunidades y contactos es independiente; buscar por la columna del
        contacto dejaba adivinar su RFC o correo desde la lista de oportunidades."""
        from djangom.contactos.models import Contacto
        from djangom.embudo.consultas import filtrar

        self.crear("Grúa para almacén")
        Contacto.objects.filter(pk=self.cliente.pk).update(rfc="MELM8305281H0", correo="compras@secreto.test")
        for q in ("MELM8305281H0", "secreto"):
            with self.subTest(q=q):
                self.assertEqual(list(filtrar(self.jefe, {"q": q, "estado": "todas"})[0]), [])
        self.assertEqual(len(filtrar(self.jefe, {"q": "grua", "estado": "todas"})[0]), 1)
