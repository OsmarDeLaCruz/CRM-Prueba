"""djangom.pagos, pantallas: antigüedad de saldos con su gráfica, estado de cuenta en pantalla y PDF, recibo en PDF, pagos
a proveedores (lista y alta), devolución con confirmación, vista previa del reparto (fragmento y JSON) y cobro.js.

El PDF con WeasyPrint se salta si no está instalado (extra «pdf»), como tests/test_ventas_documentos.py; el HTML del PDF
(?html=1) se prueba siempre.
"""

import subprocess
import uuid
from datetime import date
from pathlib import Path
from unittest import mock, skipUnless

from django.test import SimpleTestCase, override_settings
from django.urls import reverse

import djangom
from djangom.exportar import DependenciaFaltante, _dependencias
from djangom.pagos import recibos
from djangom.pagos import servicios as pagos
from djangom.pagos.models import Pago, Tipo
from djangom.ventas import servicios as ventas

from .pagos_base import AJUSTES_PAGOS, FETCH, Base, D
from .test_ui_js import NODE

try:
    _dependencias.weasyprint()
    HAY_WEASYPRINT = True
except DependenciaFaltante:
    HAY_WEASYPRINT = False

EMISOR = {"nombre": "Comercial de Prueba", "rfc": "CPR010101AB1", "regimen": "601", "cp": "44100",
          "direccion": "Calle 1 #2, Guadalajara"}  # fmt: skip
PDF_FALSO = b"%PDF-1.4 prueba"
COBRO_JS = Path(djangom.__file__).parent / "pagos/static/djangom/pagos/cobro.js"


class Pantallas(Base):
    def setUp(self):
        self.a = self.pedido_de(20, date(2026, 1, 5), 30)  # 1000, vence el 4 de febrero
        self.b = self.pedido_de(10)  # 500, por vencer hoy


class AntiguedadTest(Pantallas):
    def test_tabla_por_contacto_tramos_totales_y_grafica(self):
        self.pedido_de(4, cliente=self.otro_cliente)  # 200
        self.client.force_login(self.lector)
        r = self.client.get(reverse("djangom_pagos:antiguedad"))
        self.assertEqual(r.status_code, 200)
        self.assertEqual([x["fila"].contacto for x in r.context["filas"]], [self.cliente, self.otro_cliente])
        for texto in ("Más de 90 días", "$1,700.00", "$1,500.00", "<svg", self.cliente.nombre):
            with self.subTest(texto=texto):
                self.assertContains(r, texto)
        self.assertContains(r, reverse("djangom_pagos:cuenta", args=[self.cliente.pk]))
        self.assertEqual(r.context["a"].vencido, D("1000"))

    def test_fecha_de_corte_y_por_pagar(self):
        self.client.force_login(self.lector)
        r = self.client.get(reverse("djangom_pagos:antiguedad"), {"corte": "2026-01-20"})
        self.assertEqual(r.context["a"].total, D("1000"))
        self.assertEqual(r.context["a"].totales["por_vencer"], D("1000"))
        self.assertContains(r, 'value="2026-01-20"')
        r = self.client.get(reverse("djangom_pagos:antiguedad"), {"direccion": "pago"})
        self.assertContains(r, "Sin saldos")
        self.assertNotContains(r, "<svg")
        datos = self.client.get(reverse("djangom_pagos:antiguedad"), **FETCH).json()
        self.assertEqual(datos["total"], "1500.00")

    def test_cada_contacto_liga_a_su_estado_de_cuenta(self):
        """Banco de carga (2026-10-31): la liga se arma una vez y se rellena con el pk de cada fila, en vez de un
        {% url %} por contacto (50 de 370 ms con 3,400 contactos). Tiene que dar la misma ruta que reverse."""
        self.pedido_de(4, cliente=self.otro_cliente)
        self.client.force_login(self.lector)
        r = self.client.get(reverse("djangom_pagos:antiguedad"))
        for c in (self.cliente, self.otro_cliente):
            with self.subTest(contacto=c.pk):
                ruta = reverse("djangom_pagos:cuenta", args=[c.pk])
                self.assertContains(r, f'href="{ruta}?direccion=cobro&amp;moneda=MXN"', count=1)

    @override_settings(DJANGOM={**AJUSTES_PAGOS, "PAGOS_POR_PAGINA": 1})
    def test_paginada_con_totales_de_todos_y_filtros_en_la_liga(self):
        """Banco de carga (2026-10-31): la pantalla pintaba los 3,451 contactos (2.4 MB, 236 ms). Ahora una página, del
        que más debe al que menos; la fila de totales, la gráfica y el resumen siguen siendo de todos los contactos, y
        las ligas de página conservan los filtros."""
        self.pedido_de(4, cliente=self.otro_cliente)  # 200
        self.client.force_login(self.lector)
        filtros = {"corte": date.today().isoformat(), "direccion": "cobro", "moneda": "MXN"}
        url = reverse("djangom_pagos:antiguedad")
        r = self.client.get(url, filtros)
        self.assertEqual([x["fila"].contacto for x in r.context["filas"]], [self.cliente])
        self.assertContains(r, "1-1 de 2")
        siguiente = "?corte={corte}&amp;direccion=cobro&amp;moneda=MXN&amp;pagina=2".format(**filtros)
        self.assertContains(r, f'href="{siguiente}"')
        r = self.client.get(url, {**filtros, "pagina": "2"})
        self.assertEqual([x["fila"].contacto for x in r.context["filas"]], [self.otro_cliente])
        self.assertNotContains(r, self.cliente.nombre)
        self.assertEqual(r.context["a"].total, D("1700"))
        self.assertEqual(r.context["a"].vencido, D("1000"))
        self.assertContains(r, "<tfoot>")
        self.assertContains(r, "$1,700.00")
        self.assertContains(r, "<svg")
        # La liga de exportar lleva los filtros, no la página.
        self.assertContains(r, 'exportar/?corte={corte}&amp;direccion=cobro&amp;moneda=MXN"'.format(**filtros))

    @override_settings(DJANGOM={**AJUSTES_PAGOS, "PAGOS_POR_PAGINA": 1})
    def test_el_excel_y_el_json_traen_a_todos(self):
        """Banco de carga (2026-10-31): paginar la pantalla no recorta el Excel ni el JSON."""
        from io import BytesIO

        from openpyxl import load_workbook

        self.pedido_de(4, cliente=self.otro_cliente)
        self.client.force_login(self.lector)
        r = self.client.get(reverse("djangom_pagos:exportar_antiguedad"), {"pagina": "2"})
        celdas = [str(c.value) for hoja in load_workbook(BytesIO(r.content)) for f in hoja.iter_rows() for c in f]
        self.assertIn(self.cliente.nombre, celdas)
        self.assertIn(self.otro_cliente.nombre, celdas)
        datos = self.client.get(reverse("djangom_pagos:antiguedad"), {"pagina": "2"}, **FETCH).json()
        self.assertEqual([c["id"] for c in datos["contactos"]], [self.cliente.pk, self.otro_cliente.pk])

    def test_paginada_da_las_mismas_filas_y_totales(self):
        """Banco de carga (2026-10-31): antiguedad(paginada=True) suma y ordena en la base; rebanada página por página
        tiene que dar las mismas filas, en el mismo orden (empates por nombre, como el sort en Python) y los mismos
        totales que la lista completa."""
        from djangom.contactos import servicios as contactos
        from djangom.pagos import saldos

        # Tres empatados en 1,500: en Python «Cliente Dos» < el cliente < «ábaco» (por código); con la intercalación
        # en_US de Postgres «ábaco» iría primero.
        abaco = contactos.crear(self.gerente, {"tipo": "persona", "nombre": "ábaco"})
        for c in (self.otro_cliente, abaco):
            self.pedido_de(30, cliente=c)
        completa = saldos.antiguedad(date.today())
        paginada = saldos.antiguedad(date.today(), paginada=True)
        self.assertEqual(paginada.totales, completa.totales)
        self.assertEqual(len(paginada.filas), 3)
        self.assertEqual([f.contacto for f in completa.filas][-1], abaco)
        rebanadas = [f for i in range(len(completa.filas)) for f in paginada.filas[i : i + 1]]
        self.assertEqual(
            [(f.contacto.pk, f.por_tramo) for f in rebanadas], [(f.contacto.pk, f.por_tramo) for f in completa.filas]
        )
        self.assertEqual(rebanadas[0].documentos, completa.filas[0].documentos)

    def test_la_bandeja_enlaza_las_pantallas(self):
        self.client.force_login(self.lector)
        r = self.client.get(reverse("djangom_pagos:bandeja"))
        self.assertContains(r, reverse("djangom_pagos:antiguedad"))
        self.assertContains(r, reverse("djangom_pagos:proveedores"))


@override_settings(DJANGOM={**AJUSTES_PAGOS, "VENTAS_EMISOR": EMISOR})
class CuentaTest(Pantallas):
    def setUp(self):
        super().setUp()
        self.recibo = pagos.registrar_cobro(self.cliente, "300", documentos=[(self.a, "300")], forma_pago="03")

    def test_pantalla_con_periodo(self):
        self.client.force_login(self.lector)
        url = reverse("djangom_pagos:cuenta", args=[self.cliente.pk])
        r = self.client.get(url, {"periodo": "mes", "mes": "1", "anio": "2026"})
        self.assertEqual(r.status_code, 200)
        e = r.context["e"]
        self.assertEqual((e.saldo_inicial, e.saldo_final, len(e.movimientos)), (D("0"), D("1000"), 1))
        self.assertContains(r, self.a.folio_pedido)
        self.assertContains(r, "Saldo inicial")
        self.assertContains(r, "dm-barra-periodo")
        r = self.client.get(url, {"periodo": "rango", "desde": "2026-01-01", "hasta": date.today().isoformat()})
        self.assertEqual(r.context["e"].saldo_final, D("1200"))
        self.assertContains(r, "REC-00001")
        self.assertContains(r, reverse("djangom_pagos:recibo", args=[self.recibo[0].grupo]))
        self.assertContains(r, reverse("djangom_pagos:cuenta_pdf", args=[self.cliente.pk]))
        self.assertNotContains(r, "Registrar cobro")  # lector no cobra

    def test_html_del_pdf_con_emisor(self):
        self.client.force_login(self.lector)
        url = reverse("djangom_pagos:cuenta_pdf", args=[self.cliente.pk])
        r = self.client.get(url, {"html": "1", "periodo": "anio", "anio": "2026"})
        for texto in ("Comercial de Prueba", "RFC CPR010101AB1", "Estado de cuenta", self.cliente.nombre,
                      "EJE010101AB1", "REC-00001", "$1,200.00", "--dm-primario"):  # fmt: skip
            with self.subTest(texto=texto):
                self.assertContains(r, texto)
        self.assertNotContains(r, "<link")
        with override_settings(DJANGOM={**AJUSTES_PAGOS, "VENTAS_EMISOR": EMISOR,
                                        "PAGOS_EMISOR": {"nombre": "Tesorería Propia"}}):  # fmt: skip
            self.assertContains(self.client.get(url, {"html": "1"}), "Tesorería Propia")

    def test_la_vista_del_pdf(self):
        self.client.force_login(self.lector)
        url = reverse("djangom_pagos:cuenta_pdf", args=[self.cliente.pk])
        with mock.patch.object(recibos, "pdf_cuenta", return_value=PDF_FALSO):
            r = self.client.get(url, {"descargar": "1"})
        self.assertEqual((r["Content-Type"], r.content), ("application/pdf", PDF_FALSO))
        self.assertIn("attachment", r["Content-Disposition"])
        with mock.patch.object(recibos, "pdf_cuenta", side_effect=DependenciaFaltante("Falta WeasyPrint")):
            r = self.client.get(url, **FETCH)
        self.assertFalse(r.json()["ok"])

    @skipUnless(HAY_WEASYPRINT, "WeasyPrint no está instalado (extra «pdf»)")
    def test_el_pdf_con_weasyprint(self):
        self.client.force_login(self.lector)
        r = self.client.get(reverse("djangom_pagos:cuenta_pdf", args=[self.cliente.pk]), {"periodo": "anio"})
        self.assertEqual(r["Content-Type"], "application/pdf")
        self.assertTrue(r.content.startswith(b"%PDF"))


@override_settings(DJANGOM={**AJUSTES_PAGOS, "VENTAS_EMISOR": EMISOR})
class ReciboPdfTest(Pantallas):
    def setUp(self):
        super().setUp()
        self.recibo = pagos.registrar_cobro(
            self.cliente, "1300", documentos=[(self.a, "1000"), (self.b, "300")], forma_pago="03", referencia="SPEI 77"
        )
        self.url = reverse("djangom_pagos:recibo_pdf", args=[self.recibo[0].grupo])

    def test_html_con_folio_cliente_forma_documentos_y_letra(self):
        self.client.force_login(self.lector)
        r = self.client.get(self.url, {"html": "1"})
        for texto in ("REC-00001", "Recibo de pago", "Comercial de Prueba", self.cliente.nombre, "EJE010101AB1",
                      "03 Transferencia electrónica de fondos", "SPEI 77", self.a.folio_pedido, self.b.folio_pedido,
                      "$1,300.00", "MIL TRESCIENTOS PESOS 00/100 M.N."):  # fmt: skip
            with self.subTest(texto=texto):
                self.assertContains(r, texto)
        r = self.client.get(reverse("djangom_pagos:recibo", args=[self.recibo[0].grupo]))
        self.assertContains(r, self.url)

    def test_devolucion_sin_signo_en_el_titulo(self):
        anticipo = pagos.registrar_cobro(self.otro_cliente, "400", documentos=[], anticipo=True)[0]
        devolucion = pagos.registrar_devolucion(self.otro_cliente, "150", forma_pago="01")
        html = recibos.html_recibo(devolucion)
        self.assertIn("Devolvimos", html)
        self.assertIn("CIENTO CINCUENTA PESOS", html)
        self.assertNotEqual(anticipo.grupo, devolucion[0].grupo)

    def test_la_vista_del_pdf(self):
        self.client.force_login(self.lector)
        with mock.patch.object(recibos, "pdf_recibo", return_value=PDF_FALSO):
            r = self.client.get(self.url)
        self.assertEqual((r["Content-Type"], r.content), ("application/pdf", PDF_FALSO))
        self.assertIn("inline", r["Content-Disposition"])
        self.assertIn("Recibo REC-00001.pdf", r["Content-Disposition"])

    @skipUnless(HAY_WEASYPRINT, "WeasyPrint no está instalado (extra «pdf»)")
    def test_el_pdf_con_weasyprint(self):
        self.client.force_login(self.lector)
        r = self.client.get(self.url)
        self.assertEqual(r["Content-Type"], "application/pdf")
        self.assertTrue(r.content.startswith(b"%PDF"))


class ProveedoresTest(Pantallas):
    def datos(self, **cambios):
        return {"contacto": self.proveedor.pk, "monto": "2500", "fecha": date.today().isoformat(), "forma_pago": "03",
                "moneda": "MXN", "tipo_cambio": "1", "anticipo": "on", "grupo": str(uuid.uuid4()), **cambios}  # fmt: skip

    def test_lista_con_filtros(self):
        pagos.registrar_pago_a_proveedor(self.proveedor, "2500", anticipo=True, forma_pago="03")
        self.client.force_login(self.lector)
        url = reverse("djangom_pagos:proveedores")
        r = self.client.get(url)
        self.assertContains(r, "PAG-00001")
        self.assertContains(r, "$2,500.00")
        self.assertNotContains(r, "Registrar pago")  # lector no paga
        r = self.client.get(url, {"periodo": "rango", "desde": "2026-01-01", "hasta": "2026-01-31"})
        self.assertContains(r, "Sin resultados")
        datos = self.client.get(url, {"proveedor": self.proveedor.pk}, **FETCH).json()
        self.assertEqual((datos["total"], datos["sumas"]), (1, {"MXN": "2500.00"}))

    def test_alta(self):
        self.client.force_login(self.tesorero)
        url = reverse("djangom_pagos:proveedor_nuevo")
        r = self.client.get(url, {"proveedor": self.proveedor.pk})
        self.assertContains(r, "Registrar pago a proveedor")
        self.assertEqual(r.context["form"]["contacto"].value(), self.proveedor.pk)
        r = self.client.post(url, self.datos(monto=""))
        self.assertEqual(r.status_code, 422)
        self.assertEqual(Pago.objects.count(), 0)
        r = self.client.post(url, self.datos())
        pago = Pago.objects.get()
        self.assertRedirects(r, reverse("djangom_pagos:recibo", args=[pago.grupo]), fetch_redirect_response=False)
        self.assertEqual((pago.direccion, pago.tipo, pago.monto), ("pago", Tipo.ANTICIPO, D("2500")))
        r = self.client.post(url, self.datos(contacto=self.cliente.pk))  # no es proveedor: no está en la lista
        self.assertEqual(r.status_code, 422)


class DevolucionTest(Pantallas):
    def setUp(self):
        super().setUp()
        pagos.registrar_cobro(self.cliente, "300", documentos=[], anticipo=True)
        self.url = reverse("djangom_pagos:devolver", args=[self.cliente.pk])

    def datos(self, accion, **cambios):
        return {"direccion": "cobro", "moneda": "MXN", "origen": "favor", "monto": "200", "fecha": date.today().isoformat(),
                "forma_pago": "03", "grupo": "6f1c0a52-8f3e-4c3a-9d55-0a8a1b2c3d4e", "accion": accion, **cambios}  # fmt: skip

    def test_revisar_corregir_y_confirmar(self):
        self.client.force_login(self.tesorero)
        self.assertContains(self.client.get(self.url), "Saldo a favor · $300.00")
        r = self.client.post(self.url, self.datos("revisar"))
        self.assertContains(r, "¿Registrar esta devolución?")
        self.assertContains(r, "$200.00")
        self.assertFalse(Pago.objects.filter(tipo=Tipo.DEVOLUCION).exists())
        r = self.client.post(self.url, self.datos("corregir"))
        self.assertContains(r, "Revisar devolución")
        self.assertContains(r, 'value="200"')
        r = self.client.post(self.url, self.datos("confirmar"))
        devolucion = Pago.objects.get(tipo=Tipo.DEVOLUCION)
        self.assertRedirects(r, reverse("djangom_pagos:recibo", args=[devolucion.grupo]), fetch_redirect_response=False)
        self.assertEqual(devolucion.monto, D("-200"))
        self.client.post(self.url, self.datos("confirmar"))  # doble clic: mismo grupo
        self.assertEqual(Pago.objects.filter(tipo=Tipo.DEVOLUCION).count(), 1)

    def test_no_devuelve_de_mas(self):
        self.client.force_login(self.tesorero)
        r = self.client.post(self.url, self.datos("confirmar", monto="400"))
        self.assertContains(r, "El saldo a favor es de $300.00", status_code=422)
        r = self.client.post(self.url, self.datos("revisar", monto="0"))
        self.assertContains(r, "mayor que cero", status_code=422)
        self.assertFalse(Pago.objects.filter(tipo=Tipo.DEVOLUCION).exists())

    def test_monto_enorme_es_error_del_campo(self):
        """Revisión de corrección: «1e30» tiraba la vista con InvalidOperation (500) al revisar y al confirmar."""
        self.client.force_login(self.tesorero)
        for accion in ("revisar", "confirmar"):
            with self.subTest(accion=accion):
                r = self.client.post(self.url, self.datos(accion, monto="1e30"))
                self.assertEqual(r.status_code, 422)
                self.assertIn("demasiado grande", r.context["form"].errors["monto"][0])
        self.assertFalse(Pago.objects.filter(tipo=Tipo.DEVOLUCION).exists())

    def test_aplicar_anticipo_con_monto_enorme(self):
        self.client.force_login(self.tesorero)
        anticipo = Pago.objects.get(tipo=Tipo.ANTICIPO)
        url = reverse("djangom_pagos:aplicar", args=[anticipo.pk])
        r = self.client.post(url, {"documento": self.a.pk, "monto": "1e30", "grupo": str(uuid.uuid4())}, **FETCH)
        self.assertEqual(r.status_code, 400)
        self.assertIn("demasiado grande", r.json()["errores"]["monto"][0])

    def test_de_un_pedido_pagado_de_mas_y_nada_que_devolver(self):
        pagos.registrar_cobro(self.cliente, "200", documentos=[(self.b, "200")])
        ventas.cancelar(self.b, self.vendedor, "Ya no")
        self.client.force_login(self.tesorero)
        r = self.client.get(self.url)
        self.assertContains(r, f"{self.b.folio_pedido} · pagado de más $200.00")
        r = self.client.post(self.url, self.datos("confirmar", origen=str(self.b.pk), monto="200"))
        self.assertEqual(r.status_code, 302)
        self.b.refresh_from_db()
        self.assertEqual(pagos.saldo_de(self.b), D("0"))
        r = self.client.get(reverse("djangom_pagos:devolver", args=[self.otro_cliente.pk]))
        self.assertContains(r, "Nada que devolver")

    def test_enlaces_desde_el_contacto_y_la_cuenta(self):
        self.client.force_login(self.tesorero)
        r = self.client.get(reverse("djangom_contactos:detalle", args=[self.cliente.pk]), {"pestana": "cuenta"})
        self.assertContains(r, reverse("djangom_pagos:cuenta", args=[self.cliente.pk]))
        self.assertContains(r, self.url)
        r = self.client.get(reverse("djangom_pagos:cuenta", args=[self.cliente.pk]))
        self.assertContains(r, self.url)


class PermisosTest(Pantallas):
    def test_sin_modulo_403_ajeno_404_y_escritura_solo_administrar(self):
        recibo = pagos.registrar_cobro(self.cliente, "100", documentos=[(self.a, "100")])
        cuenta = reverse("djangom_pagos:cuenta", args=[self.cliente.pk])
        lecturas = [reverse("djangom_pagos:antiguedad"), cuenta, reverse("djangom_pagos:proveedores"),
                    reverse("djangom_pagos:recibo_pdf", args=[recibo[0].grupo])]  # fmt: skip
        self.client.force_login(self.vendedor)  # sin módulo pagos
        for url in lecturas:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(self.cobrador)
        for url in (
            reverse("djangom_pagos:proveedor_nuevo"),
            reverse("djangom_pagos:devolver", args=[self.cliente.pk]),
        ):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(self.tesorero)
        for url in (reverse("djangom_pagos:cuenta", args=[999999]), reverse("djangom_pagos:devolver", args=[999999]),
                    reverse("djangom_pagos:recibo_pdf", args=[uuid.uuid4()])):  # fmt: skip
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 404)


class PreviaTest(Pantallas):
    def datos(self, **cambios):
        return {"cliente": self.cliente.pk, "monto": "1200", "fecha": date.today().isoformat(), "forma_pago": "03",
                "moneda": "MXN", "tipo_cambio": "1", "grupo": str(uuid.uuid4()), **cambios}  # fmt: skip

    def test_la_pagina_trae_cobro_js(self):
        self.client.force_login(self.cobrador)
        r = self.client.get(reverse("djangom_pagos:cobrar"), {"cliente": self.cliente.pk})
        self.assertContains(r, 'data-dm-cobro-previa="/pagos/cobrar/previa/"')
        self.assertContains(r, "djangom/pagos/cobro.js")
        self.assertContains(r, 'id="dm-pagos-reparto" aria-live="polite"')

    def test_fragmento_y_json(self):
        self.client.force_login(self.cobrador)
        url = reverse("djangom_pagos:previa")
        r = self.client.post(url, self.datos(**{f"aplicar-{self.a.pk}": "1000", f"aplicar-{self.b.pk}": "200"}))
        self.assertContains(r, "Así se reparte $1,200.00")
        self.assertNotContains(r, "<html")
        r = self.client.post(url, self.datos(**{f"aplicar-{self.b.pk}": "600"}))
        self.assertContains(r, "solo debe $500.00")
        r = self.client.post(url, self.datos(monto="abc"))
        self.assertContains(r, "no es un número")
        r = self.client.post(reverse("djangom_pagos:cobrar"), self.datos(monto="1e30", accion="registrar"))
        self.assertEqual(r.status_code, 422)
        self.assertIn("demasiado grande", r.context["form"].errors["monto"][0])
        r = self.client.post(url, self.datos(monto="1e30"), **FETCH)
        self.assertIn("demasiado grande", r.json()["errores"]["monto"][0])
        r = self.client.post(url, self.datos(monto="abc"), **FETCH)
        self.assertEqual(r.status_code, 400)
        self.assertFalse(r.json()["ok"])
        self.assertEqual(Pago.objects.count(), 0)
        self.client.force_login(self.lector)
        self.assertEqual(self.client.post(url, self.datos()).status_code, 403)


class CobroJsTest(SimpleTestCase):
    @skipUnless(NODE, "sin node")
    def test_node_check(self):
        resultado = subprocess.run([NODE, "--check", str(COBRO_JS)], capture_output=True, text=True)
        self.assertEqual(resultado.returncode, 0, resultado.stderr)

    def test_no_reparte_en_js_y_pide_html(self):
        texto = COBRO_JS.read_text(encoding="utf-8")
        codigo = texto[texto.index("*/") :]
        self.assertLess(texto.count("\n"), 1000)
        self.assertNotIn('"X-Requested-With"', codigo)  # con él la vista contestaría JSON
        self.assertNotIn("parseFloat", codigo)
        self.assertNotIn("Number(", codigo)
