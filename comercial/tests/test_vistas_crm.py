"""Pantallas del CRM, forecast y configuración del embudo: permisos por rol, alcance de Ventas, empresa activa y el
camino feliz de cada acción."""

from datetime import timedelta
from decimal import Decimal as D

from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from django.utils import timezone
from djangom.actividades.models import Actividad, Estado
from djangom.adjuntos.models import Adjunto
from djangom.embudo.models import Etapa, MotivoPerdida

from comercial import servicios as s
from comercial.models import FichaOportunidad, ResultadoSeguimiento
from nucleo.empresa import SESION_EMPRESA
from nucleo.tests import fabrica
from nucleo.tests.base import Base


class Escenario(Base):
    def setUp(self):
        self.etapas = fabrica.etapas()
        self.coe, self.cdm = fabrica.razon("COE"), fabrica.razon("CDM")
        self.cliente = fabrica.cliente()
        self.vendedor = self.usuario("ventas", "vende@prueba.mx")
        self.otro = self.usuario("ventas", "otro@prueba.mx")
        self.motivo = MotivoPerdida.objects.get_or_create(nombre="Precio")[0]
        self.resultado = ResultadoSeguimiento.objects.create(nombre="Interesado")
        self.mia = self.oportunidad("Bomba para planta 1", self.vendedor, self.coe)
        self.ajena = self.oportunidad("Variador ajeno", self.otro, self.cdm)

    def oportunidad(self, titulo, vendedor, razon, **ficha):
        return s.crear_oportunidad(
            vendedor, razon_social=razon,
            datos={"titulo": titulo, "contacto": self.cliente, "monto": D("80000"),
                   "etapa": self.etapas["Primera llamada"], "cierre_estimado": timezone.localdate()},
            ficha=ficha,
        )  # fmt: skip

    def url(self, nombre, *args):
        return reverse(f"comercial:{nombre}", args=args)


class PermisosTest(Escenario):
    def test_listado_por_rol(self):
        for rol, codigo in [("direccion", 200), ("administracion", 200), ("ventas", 200), ("compras", 403),
                            ("almacen", 403), ("taller", 403)]:  # fmt: skip
            with self.subTest(rol=rol):
                self.client.force_login(self.usuario(rol, f"{rol}-l@prueba.mx"))
                self.assertEqual(self.client.get(self.url("crm")).status_code, codigo)

    def test_cliente_portal_no_entra(self):
        self.entrar("cliente_portal")
        for nombre, args in [("crm", ()), ("forecast", ()), ("oportunidad_detalle", (self.mia.pk,))]:
            self.assertIn(self.client.get(self.url(nombre, *args)).status_code, (302, 403, 404))

    def test_ventas_ve_solo_lo_suyo(self):
        self.client.force_login(self.vendedor)
        r = self.client.get(self.url("crm"))
        self.assertContains(r, "Bomba para planta 1")
        self.assertNotContains(r, "Variador ajeno")
        self.assertNotContains(r, 'name="vendedor"')
        self.assertEqual(self.client.get(self.url("oportunidad_detalle", self.ajena.pk)).status_code, 404)
        self.assertEqual(self.client.post(self.url("oportunidad_ganar", self.ajena.pk)).status_code, 404)
        r = self.client.get(self.url("forecast"))
        self.assertContains(r, "Bomba para planta 1")
        self.assertNotContains(r, "Variador ajeno")

    def test_compras_no_mueve_en_el_tablero(self):
        self.entrar("compras")
        r = self.client.post(self.url("crm_tablero_mover"),
                             {"objeto": self.mia.pk, "columna": self.etapas["Cotización enviada"].pk})  # fmt: skip
        self.assertEqual(r.status_code, 403)

    def test_embudo_solo_configuracion(self):
        self.entrar("ventas")
        self.assertEqual(self.client.get(self.url("embudo")).status_code, 403)
        self.entrar("administracion")
        self.assertEqual(self.client.get(self.url("embudo")).status_code, 200)


class ListadoTest(Escenario):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.usuario("direccion"))

    def test_empresa_activa(self):
        sesion = self.client.session
        sesion[SESION_EMPRESA] = self.coe.pk
        sesion.save()
        r = self.client.get(self.url("crm"))
        self.assertContains(r, "Bomba para planta 1")
        self.assertNotContains(r, "Variador ajeno")

    def test_filtros_y_aviso_de_vencidas(self):
        ayer = timezone.localdate() - timedelta(days=1)
        s.editar_oportunidad(self.mia, self.vendedor, ficha={"proxima_accion": "Llamar", "fecha_proxima_accion": ayer})
        r = self.client.get(self.url("crm"))
        self.assertContains(r, "Ver vencidas (1)")
        self.assertContains(r, "?vencidas=1")
        self.assertNotContains(r, "Quitar filtros")
        for valor in ("1", "on"):
            r = self.client.get(self.url("crm"), {"vencidas": valor})
            self.assertContains(r, "Bomba para planta 1")
            self.assertNotContains(r, "Variador ajeno")
            self.assertContains(r, "Quitar filtros")
        r = self.client.get(self.url("crm"), {"q": "variador"})
        self.assertNotContains(r, "Bomba para planta 1")
        r = self.client.get(self.url("crm"), {"monto_min": "90000"})
        self.assertContains(r, "No hay oportunidades")
        hoy = timezone.localdate()
        r = self.client.get(self.url("crm"), {"cierre_on": "1", "cierre_periodo": "mes", "cierre_mes": hoy.month,
                                              "cierre_anio": hoy.year})  # fmt: skip
        self.assertContains(r, "Bomba para planta 1")
        r = self.client.get(self.url("crm"), {"cierre_on": "1", "cierre_periodo": "anio", "cierre_anio": hoy.year + 1})
        self.assertNotContains(r, "Bomba para planta 1")

    def test_monto_en_dolares_lleva_su_equivalente_en_pesos(self):
        from nucleo.models import Parametros

        p = Parametros.actuales()
        p.tc_usd = D("18.50")
        p.save()
        self.mia.moneda = "USD"
        self.mia.save()
        r = self.client.get(self.url("crm"))
        self.assertContains(r, "$80,000.00 USD")
        self.assertContains(r, "≈ $1,480,000.00 MXN")

    def test_tablero_y_mover(self):
        r = self.client.get(self.url("crm"), {"vista": "tablero"})
        self.assertContains(r, "data-dm-tablero")
        self.assertContains(r, "Bomba para planta 1")
        destino = self.etapas["Cotización enviada"]
        r = self.client.post(self.url("crm_tablero_mover"), {"objeto": self.mia.pk, "columna": destino.pk},
                             HTTP_ACCEPT="application/json")  # fmt: skip
        self.assertEqual(r.status_code, 200, r.content)
        self.mia.refresh_from_db()
        self.assertEqual(self.mia.etapa, destino)
        perdida = self.etapas["Perdida"]
        r = self.client.post(self.url("crm_tablero_mover"), {"objeto": self.mia.pk, "columna": perdida.pk},
                             HTTP_ACCEPT="application/json")  # fmt: skip
        self.assertEqual(r.status_code, 400)
        r = self.client.post(self.url("crm_tablero_mover"), {"objeto": self.mia.pk, "columna": perdida.pk,
                                                             "perder-motivo": self.motivo.pk},
                             HTTP_ACCEPT="application/json")  # fmt: skip
        self.assertEqual(r.status_code, 200, r.content)

    def test_forecast(self):
        r = self.client.get(self.url("forecast"))
        self.assertContains(r, "Pipeline directivo")
        self.assertContains(r, "2 oportunidades")
        self.assertContains(r, "Sin marca")


class DetalleTest(Escenario):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.vendedor)
        self.detalle = self.url("oportunidad_detalle", self.mia.pk)

    def test_detalle_y_editar(self):
        self.assertContains(self.client.get(self.detalle), "Datos de la oportunidad")
        manana = timezone.localdate() + timedelta(days=1)
        r = self.client.post(self.url("oportunidad_editar", self.mia.pk), {
            "titulo": "Bomba grande", "monto": "120000", "moneda": "MXN", "categoria_forecast": "comprometido",
            "proxima_accion": "Visitar al cliente", "fecha_proxima_accion": manana.isoformat()})
        self.assertRedirects(r, self.detalle)
        ficha = FichaOportunidad.objects.get(pk=self.mia.pk)
        self.assertEqual((ficha.categoria_forecast, ficha.proxima_accion), ("comprometido", "Visitar al cliente"))
        r = self.client.post(self.url("oportunidad_editar", self.mia.pk), {"titulo": "", "monto": "1", "moneda": "MXN",
                                                                           "categoria_forecast": "potencial"})
        self.assertEqual(r.status_code, 422)

    def test_seguimiento_encadena_y_actualiza_la_ficha(self):
        manana = timezone.localdate() + timedelta(days=1)
        datos = {"seg-tipo": "llamada", "seg-resultado": self.resultado.pk, "seg-descripcion": "Pidió precio",
                 "seg-proxima_accion": "Enviar cotización", "seg-fecha_proxima_accion": manana.isoformat()}
        self.assertEqual(self.client.post(self.url("oportunidad_seguimiento", self.mia.pk), datos).status_code, 302)
        datos |= {"seg-descripcion": "Recibió la cotización", "seg-proxima_accion": "", "seg-fecha_proxima_accion": ""}
        self.client.post(self.url("oportunidad_seguimiento", self.mia.pk), datos)
        ficha = FichaOportunidad.objects.get(pk=self.mia.pk)
        self.assertEqual(ficha.proxima_accion, "")
        self.assertFalse(Actividad.objects.filter(object_id=str(self.mia.pk), estado=Estado.PENDIENTE).exists())
        r = self.client.get(self.detalle, {"resultado": self.resultado.pk})
        self.assertContains(r, "Recibió la cotización")
        self.assertContains(r, "Interesado")
        r = self.client.post(self.url("oportunidad_seguimiento", self.mia.pk), {"seg-tipo": "llamada"})
        self.assertEqual(r.status_code, 422)

    def test_ganar_perder_reabrir(self):
        r = self.client.post(self.url("oportunidad_perder", self.mia.pk), {})
        self.assertEqual(r.status_code, 422)
        self.client.post(self.url("oportunidad_perder", self.mia.pk), {"perder-motivo": self.motivo.pk})
        self.mia.refresh_from_db()
        self.assertTrue(self.mia.etapa.perdida)
        self.client.post(self.url("oportunidad_reabrir", self.mia.pk))
        self.client.post(self.url("oportunidad_mover", self.mia.pk), {"etapa": self.etapas["Cotización enviada"].pk})
        self.client.post(self.url("oportunidad_ganar", self.mia.pk))
        self.mia.refresh_from_db()
        self.assertTrue(self.mia.etapa.ganada)

    def test_documentos(self):
        archivo = SimpleUploadedFile("nota.pdf", b"%PDF-1.4\n%prueba\n", content_type="application/pdf")
        r = self.client.post(self.url("oportunidad_adjunto_subir", self.mia.pk), {"doc-archivo": archivo})
        self.assertEqual(r.status_code, 302, getattr(r, "content", b"")[:300])
        adjunto = Adjunto.objects.get()
        self.assertEqual(self.client.get(self.url("oportunidad_adjunto", self.mia.pk, adjunto.pk)).status_code, 200)
        self.assertEqual(self.client.get(self.url("oportunidad_adjunto", self.ajena.pk, adjunto.pk)).status_code, 404)
        self.client.post(self.url("oportunidad_adjunto_quitar", self.mia.pk, adjunto.pk))
        adjunto.refresh_from_db()
        self.assertTrue(adjunto.archivado)

    def test_ventas_no_liga_ni_ve_la_cotizacion_de_otro_vendedor_del_mismo_cliente(self):
        bomba = fabrica.producto("00-1030-56", precio="1000", costo="600")
        ajena = s.guardar_cotizacion(None, self.otro, razon_social=self.coe, datos={"cliente": self.cliente},
                                     partidas=[{"producto": bomba, "cantidad": 1}])  # fmt: skip
        r = self.client.post(self.url("oportunidad_ligar", self.mia.pk), {"cotizacion": ajena.pk})
        self.assertEqual(r.status_code, 422)
        ajena.refresh_from_db()
        self.assertNotEqual(ajena.oportunidad_id, self.mia.pk)
        self.assertNotContains(self.client.get(self.detalle), ajena.folio)

    def test_ligar_cotizacion_y_alerta_bajo_costo(self):
        bomba = fabrica.producto("00-1030-55", precio="1000", costo="600")
        cot = s.guardar_cotizacion(None, self.vendedor, razon_social=self.coe, datos={"cliente": self.cliente},
                                   partidas=[{"producto": bomba, "cantidad": 1, "precio_unitario": "500"}])  # fmt: skip
        r = self.client.post(self.url("oportunidad_ligar", self.mia.pk), {"cotizacion": cot.pk})
        self.assertEqual(r.status_code, 302)
        r = self.client.get(self.detalle)
        self.assertContains(r, cot.folio)
        self.assertContains(r, "es menor que el costo")
        self.assertContains(self.client.get(self.url("crm")), "Bajo costo")
        self.client.post(self.url("oportunidad_desligar", self.mia.pk))
        self.assertContains(self.client.get(self.detalle), "Sin cotización ligada")

    def test_alta(self):
        r = self.client.post(self.url("oportunidad_nueva"), {
            "razon_social": self.coe.pk, "contacto": self.cliente.pk, "titulo": "Sellos", "monto": "5000",
            "moneda": "MXN", "etapa": self.etapas["Primera llamada"].pk, "categoria_forecast": "potencial"})
        nueva = FichaOportunidad.objects.get(oportunidad__titulo="Sellos").oportunidad
        self.assertRedirects(r, self.url("oportunidad_detalle", nueva.pk))
        self.assertEqual(nueva.responsable, self.vendedor)


class EmbudoTest(Escenario):
    def test_etapas_y_resultados(self):
        self.entrar("direccion")
        r = self.client.post(self.url("etapa_nueva"), {"nombre": "Demostración", "orden": "", "probabilidad": "30",
                                                       "tipo": "abierta", "tono": "activo", "activa": "on"})
        self.assertEqual(r.status_code, 302, getattr(r, "content", b"")[:500])
        etapa = Etapa.objects.get(nombre="Demostración")
        self.client.post(self.url("etapa_eliminar", etapa.pk))
        self.assertFalse(Etapa.objects.filter(nombre="Demostración").exists())
        self.client.post(self.url("etapa_eliminar", self.etapas["Primera llamada"].pk))
        self.assertTrue(Etapa.objects.filter(pk=self.etapas["Primera llamada"].pk).exists())
        r = self.client.post(self.url("resultado_nuevo"), {"nombre": "interesado", "orden": "1", "activo": "on"})
        self.assertContains(r, "Ese resultado ya existe", status_code=422)
        self.client.post(self.url("resultado_nuevo"), {"nombre": "Sin respuesta", "orden": "2", "activo": "on"})
        self.assertTrue(ResultadoSeguimiento.objects.filter(nombre="Sin respuesta").exists())
        self.assertContains(self.client.get(reverse("configuracion:inicio")), self.url("embudo"))


class ExportarTest(Escenario):
    def titulos(self, respuesta) -> list[str]:
        import io

        from openpyxl import load_workbook

        self.assertEqual(respuesta.status_code, 200)
        self.assertIn("spreadsheet", respuesta["Content-Type"])
        hoja = load_workbook(io.BytesIO(respuesta.content)).active
        return [str(c.value) for fila in hoja.iter_rows() for c in fila if c.value in ("Bomba para planta 1", "Variador ajeno", "Sello chico")]

    def test_respeta_filtros(self):
        self.entrar("direccion")
        chica = self.oportunidad("Sello chico", self.vendedor, self.coe)
        chica.monto = D("1000")
        chica.save()
        self.assertEqual(sorted(self.titulos(self.client.get(self.url("crm_exportar")))),
                         ["Bomba para planta 1", "Sello chico", "Variador ajeno"])
        self.assertEqual(self.titulos(self.client.get(self.url("crm_exportar"), {"vendedor": self.otro.pk})),
                         ["Variador ajeno"])
        self.assertEqual(sorted(self.titulos(self.client.get(self.url("crm_exportar"), {"monto_min": "5000"}))),
                         ["Bomba para planta 1", "Variador ajeno"])
        self.assertEqual(self.titulos(self.client.get(self.url("crm_exportar"), {"etapa": self.etapas["Cotización enviada"].pk})), [])
        self.assertEqual(self.titulos(self.client.get(self.url("crm_exportar"), {"estado": "ganada"})), [])
        r = self.client.post(f"{self.url('crm_exportar')}?monto_min=5000", {"ids": [chica.pk, self.mia.pk]})
        self.assertEqual(self.titulos(r), ["Bomba para planta 1"])
        r = self.client.get(self.url("crm"))
        self.assertContains(r, "Exportar a Excel")
        self.assertContains(r, "Exportar las elegidas")

    def test_ventas_no_exporta_lo_ajeno(self):
        self.client.force_login(self.vendedor)
        self.assertEqual(self.titulos(self.client.get(self.url("crm_exportar"))), ["Bomba para planta 1"])
        r = self.client.post(self.url("crm_exportar"), {"ids": [self.ajena.pk, self.mia.pk]})
        self.assertEqual(self.titulos(r), ["Bomba para planta 1"])
        self.client.force_login(self.usuario("compras", "compras-x@prueba.mx"))
        self.assertEqual(self.client.get(self.url("crm_exportar")).status_code, 403)
