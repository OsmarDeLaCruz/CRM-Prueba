"""djangom.compras, vistas: permisos y alcance por comprador, listado (página, htmx, JSON y Excel), captura con recálculo
en el servidor, detalle, recepción, cuentas por pagar, alta de factura por XML, pago, PDF (sin WeasyPrint se salta),
correo y la sección en el detalle del contacto.

Hallazgos de origen: ninguno (módulo en incubación, docs/dominio.md).
"""

from unittest import mock, skipUnless

from django.core import mail
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse
from django.utils import timezone

from djangom.compras import documentos, servicios
from djangom.compras.models import Estado, EstadoFactura, FacturaProveedor, OrdenCompra
from djangom.exportar import DependenciaFaltante, _dependencias
from tests.busqueda_base import BusquedaNormalizada

from .compras_base import AJUSTES, FETCH, HTMX, Base, D, xml

try:
    _dependencias.weasyprint()
    HAY_WEASYPRINT = True
except DependenciaFaltante:
    HAY_WEASYPRINT = False

PDF_FALSO = b"%PDF-1.4 prueba"


def captura(proveedor, filas, **extra) -> dict:
    """El POST de la captura con sus partidas: [(producto o None, cantidad, costo, descripción)]."""
    datos = {
        "proveedor": proveedor.pk, "fecha": timezone.localdate().isoformat(), "moneda": "MXN", "tipo_cambio": "1",
        "condicion": "contado", "dias_credito": "0", "partidas-TOTAL_FORMS": str(len(filas)),
        "partidas-INITIAL_FORMS": "0", "partidas-MIN_NUM_FORMS": "0", "partidas-MAX_NUM_FORMS": "200",
    }  # fmt: skip
    for i, (producto, cantidad, costo, descripcion) in enumerate(filas):
        datos.update({
            f"partidas-{i}-producto": producto.pk if producto else "", f"partidas-{i}-cantidad": cantidad,
            f"partidas-{i}-precio_unitario": costo, f"partidas-{i}-descripcion": descripcion,
            f"partidas-{i}-ORDER": str(i + 1),
        })  # fmt: skip
    return {**datos, **extra}


class PermisosTest(Base):
    def test_sin_sesion_va_a_entrar(self):
        r = self.client.get(reverse("djangom_compras:listado"))
        self.assertEqual(r.status_code, 302)
        self.assertIn("/entrar/", r["Location"])

    def test_consulta_ve_pero_no_escribe(self):
        o = self.orden()
        self.client.force_login(self.consulta)
        self.assertEqual(self.client.get(reverse("djangom_compras:detalle", args=[o.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse("djangom_compras:nueva")).status_code, 403)
        self.assertEqual(self.client.post(reverse("djangom_compras:enviar", args=[o.pk])).status_code, 403)

    def test_pagar_pide_pagos_administrar(self):
        f = servicios.registrar_factura(self.comprador, {}, xml=xml())
        self.client.force_login(self.comprador)
        r = self.client.post(reverse("djangom_compras:pagar", args=[f.pk]), {"monto": "100", "fecha": "2026-10-10"})
        self.assertEqual(r.status_code, 403)

    def test_alcance_por_comprador(self):
        mia, ajena = self.orden(), self.orden(usuario=self.otro)
        with self.settings(DJANGOM={**AJUSTES, "COMPRAS_ALCANCE_POR_COMPRADOR": True}):
            self.client.force_login(self.comprador)
            r = self.client.get(reverse("djangom_compras:listado"), **FETCH)
            self.assertEqual([x["id"] for x in r.json()["resultados"]], [mia.pk])
            self.assertEqual(self.client.get(reverse("djangom_compras:detalle", args=[ajena.pk])).status_code, 404)
            self.client.force_login(self.gerente)
            r = self.client.get(reverse("djangom_compras:listado"), **FETCH)
            self.assertEqual(len(r.json()["resultados"]), 2)


class ListadoTest(Base):
    def setUp(self):
        self.client.force_login(self.comprador)

    def test_pagina_htmx_y_json(self):
        o = self.enviada()
        self.orden(proveedor=self.otro_proveedor)
        r = self.client.get(reverse("djangom_compras:listado"))
        self.assertContains(r, o.folio)
        self.assertContains(r, "Nueva orden")
        r = self.client.get(reverse("djangom_compras:listado"), {"estado": "por_recibir"}, **HTMX)
        self.assertTemplateUsed(r, "djangom/compras/_resultados.html")
        self.assertContains(r, o.folio)
        r = self.client.get(reverse("djangom_compras:listado"), {"proveedor": self.otro_proveedor.pk}, **FETCH)
        datos = r.json()
        self.assertEqual((datos["total"], datos["resultados"][0]["proveedor"]), (1, "Otra Proveedora"))
        self.assertEqual(datos["sumas"], [{"moneda": "MXN", "total": "580.00", "ordenes": 1}])

    def test_periodo_y_busqueda(self):
        o = self.orden()
        r = self.client.get(reverse("djangom_compras:listado"), {"periodo": "este_mes", "q": o.folio}, **FETCH)
        self.assertEqual(r.json()["total"], 1)

    def test_vacio_y_excel(self):
        r = self.client.get(reverse("djangom_compras:listado"))
        self.assertContains(r, "Todavía no hay órdenes de compra")
        self.orden()
        r = self.client.get(reverse("djangom_compras:exportar"))
        self.assertEqual(r.status_code, 200)
        self.assertIn("spreadsheetml", r["Content-Type"])


class CapturaTest(Base):
    def setUp(self):
        self.client.force_login(self.comprador)

    def test_formulario_y_alta(self):
        r = self.client.get(reverse("djangom_compras:nueva"), {"proveedor": self.proveedor.pk})
        self.assertContains(r, "data-dm-documento-captura")
        self.assertContains(r, reverse("djangom_compras:buscar_producto"))
        r = self.client.post(reverse("djangom_compras:nueva"), captura(self.proveedor, [(self.tornillo, "10", "", "")]))
        orden = OrdenCompra.objects.get()
        self.assertRedirects(r, reverse("djangom_compras:detalle", args=[orden.pk]), fetch_redirect_response=False)
        self.assertEqual(orden.total, D("580.00"))

    def test_error_vuelve_con_422(self):
        r = self.client.post(reverse("djangom_compras:nueva"), captura(self.cliente, [(self.tornillo, "1", "", "")]))
        self.assertEqual(r.status_code, 422)
        self.assertFalse(OrdenCompra.objects.exists())

    def test_calcular_no_guarda(self):
        r = self.client.post(
            reverse("djangom_compras:calcular"), captura(self.proveedor, [(None, "2", "100", "Servicio")])
        )
        datos = r.json()
        self.assertEqual(datos["renglones"]["partidas-0"]["importe"], "$200.00")
        self.assertIn("$232.00", datos["totales"])
        self.assertFalse(OrdenCompra.objects.exists())

    def test_editar_solo_borrador(self):
        o = self.enviada()
        r = self.client.get(reverse("djangom_compras:editar", args=[o.pk]))
        self.assertRedirects(r, reverse("djangom_compras:detalle", args=[o.pk]), fetch_redirect_response=False)
        b = self.orden()
        r = self.client.get(reverse("djangom_compras:editar", args=[b.pk]))
        self.assertContains(r, 'name="orden"')

    def test_busqueda_de_producto_propone_el_costo(self):
        r = self.client.get(reverse("djangom_compras:buscar_producto"), {"q": "T-1"})
        primero = r.json()["resultados"][0]
        self.assertEqual((primero["codigo"], primero["precio"], primero["sin_precio"]), ("T-1", "50.0000", False))


class DetalleYAccionesTest(Base):
    def setUp(self):
        self.client.force_login(self.comprador)

    def test_detalle_y_enviar(self):
        o = self.orden()
        r = self.client.get(reverse("djangom_compras:detalle", args=[o.pk]))
        self.assertContains(r, "Marcar como enviada")
        self.assertContains(r, "$580.00")
        r = self.client.post(reverse("djangom_compras:enviar", args=[o.pk]), **FETCH)
        self.assertEqual(r.json()["estado"], Estado.ENVIADA)

    def test_recibir_por_la_pantalla(self):
        o = self.enviada()
        p = o.partidas.get()
        r = self.client.get(reverse("djangom_compras:recibir", args=[o.pk]))
        self.assertContains(r, f"cantidad_{p.pk}")
        r = self.client.post(
            reverse("djangom_compras:recibir", args=[o.pk]),
            {f"cantidad_{p.pk}": "12", "fecha": timezone.localdate().isoformat()},
        )
        self.assertContains(r, "solo falta recibir 10", status_code=422)
        r = self.client.post(
            reverse("djangom_compras:recibir", args=[o.pk]),
            {f"cantidad_{p.pk}": "4", "fecha": timezone.localdate().isoformat()},
        )
        o.refresh_from_db()
        self.assertEqual(o.estado, Estado.RECIBIDA_PARCIAL)
        r = self.client.get(reverse("djangom_compras:detalle", args=[o.pk]))
        self.assertContains(r, "Recepción 1")
        recepcion = o.recepciones.get()
        r = self.client.post(
            reverse("djangom_compras:revertir_recepcion", args=[recepcion.pk]), {"revertir-motivo": "Error"}, **FETCH
        )
        self.assertTrue(r.json()["ok"])

    def test_cancelar_pide_motivo(self):
        o = self.orden()
        r = self.client.post(reverse("djangom_compras:cancelar", args=[o.pk]), {}, **FETCH)
        self.assertEqual(r.status_code, 400)
        self.client.post(reverse("djangom_compras:cancelar", args=[o.pk]), {"motivo": "Ya no"}, **FETCH)
        o.refresh_from_db()
        self.assertEqual(o.estado, Estado.CANCELADA)

    def test_pdf_html_sin_weasyprint(self):
        o = self.orden()
        r = self.client.get(reverse("djangom_compras:pdf", args=[o.pk]), {"html": 1})
        self.assertContains(r, o.folio)
        self.assertContains(r, "Costo unitario")
        self.assertContains(r, "QUINIENTOS OCHENTA PESOS")

    @skipUnless(HAY_WEASYPRINT, "WeasyPrint no está instalado (extra «pdf»)")
    def test_pdf_con_weasyprint(self):
        o = self.orden()
        r = self.client.get(reverse("djangom_compras:pdf", args=[o.pk]))
        self.assertEqual(r["Content-Type"], "application/pdf")
        self.assertTrue(r.content.startswith(b"%PDF"))

    @mock.patch.object(documentos, "pdf_de", return_value=PDF_FALSO)
    def test_correo_manda_el_pdf_y_envia_el_borrador(self, _pdf):
        o = self.orden()
        r = self.client.post(
            reverse("djangom_compras:correo", args=[o.pk]),
            {"para": "ventas@proveedora.test", "asunto": "Orden", "mensaje": "Hola"}, **FETCH,
        )  # fmt: skip
        self.assertTrue(r.json()["ok"])
        self.assertEqual(mail.outbox[0].attachments[0][0], f"Orden de compra {o.folio}.pdf")
        o.refresh_from_db()
        self.assertEqual(o.estado, Estado.ENVIADA)


class FacturasVistasTest(Base):
    def test_alta_por_xml_y_cuentas_por_pagar(self):
        orden = self.recibida("4")
        self.client.force_login(self.comprador)
        r = self.client.get(reverse("djangom_compras:factura_nueva"), {"orden": orden.pk})
        self.assertContains(r, "XML del CFDI")
        archivo = SimpleUploadedFile("factura.xml", xml(), content_type="text/xml")
        r = self.client.post(reverse("djangom_compras:factura_nueva"), {"xml": archivo, "ordenes": [orden.pk]}, **FETCH)
        datos = r.json()
        self.assertTrue(datos["ok"], datos)
        self.assertEqual(len(datos["avisos"]), 1)
        f = FacturaProveedor.objects.get()
        r = self.client.get(reverse("djangom_compras:factura", args=[f.pk]))
        self.assertContains(r, "6F1D2A3B-4C5D-4E6F-8A9B-0C1D2E3F4A5B")
        self.assertContains(r, "IVA 16 %")
        self.assertContains(r, "de más")
        r = self.client.get(reverse("djangom_compras:facturas"), **FETCH)
        fila = r.json()["resultados"][0]
        self.assertEqual((fila["numero"], fila["saldo"]), ("A-1024", "580.00"))
        r = self.client.get(reverse("djangom_compras:facturas"), {"estado": "pagada"}, **HTMX)
        self.assertTemplateUsed(r, "djangom/compras/_facturas.html")
        self.assertEqual(self.client.get(reverse("djangom_compras:exportar_facturas")).status_code, 200)

    def test_xml_malicioso_por_la_pantalla(self):
        self.client.force_login(self.comprador)
        archivo = SimpleUploadedFile("factura.xml", xml("malicioso_xxe.xml"), content_type="text/xml")
        r = self.client.post(reverse("djangom_compras:factura_nueva"), {"xml": archivo})
        self.assertContains(r, "DOCTYPE", status_code=422)
        self.assertFalse(FacturaProveedor.objects.exists())

    def test_pago_parcial_por_la_pantalla(self):
        f = servicios.registrar_factura(self.comprador, {}, xml=xml())
        self.client.force_login(self.gerente)
        r = self.client.get(reverse("djangom_compras:factura", args=[f.pk]))
        self.assertContains(r, "Registrar pago")
        hoy = timezone.localdate().isoformat()
        r = self.client.post(
            reverse("djangom_compras:pagar", args=[f.pk]), {"monto": "200.00", "fecha": hoy, "forma_pago": "03"},
            **FETCH,
        )  # fmt: skip
        self.assertTrue(r.json()["ok"])
        f.refresh_from_db()
        self.assertEqual(f.estado, EstadoFactura.PAGADA_PARCIAL)
        r = self.client.get(reverse("djangom_compras:facturas"), **FETCH)
        self.assertEqual(r.json()["resultados"][0]["saldo"], "380.00")
        r = self.client.post(reverse("djangom_compras:pagar", args=[f.pk]), {"monto": "900.00", "fecha": hoy}, **FETCH)
        self.assertFalse(r.json()["ok"])

    def test_cancelar_factura(self):
        f = servicios.registrar_factura(self.comprador, {}, xml=xml())
        self.client.force_login(self.comprador)
        r = self.client.post(reverse("djangom_compras:cancelar_factura", args=[f.pk]), {"motivo": "Duplicada"}, **FETCH)
        self.assertTrue(r.json()["ok"])
        f.refresh_from_db()
        self.assertEqual(f.estado, EstadoFactura.CANCELADA)


@override_settings(DJANGOM=AJUSTES)
class SeccionDelContactoTest(Base):
    def test_proveedor_muestra_sus_compras(self):
        o = self.enviada()
        self.client.force_login(self.gerente)
        r = self.client.get(reverse("djangom_contactos:detalle", args=[self.proveedor.pk]))
        self.assertContains(r, "?pestana=compras")
        self.assertNotContains(r, o.folio)  # solo se pinta la pestaña abierta
        r = self.client.get(reverse("djangom_contactos:detalle", args=[self.proveedor.pk]), {"pestana": "compras"})
        self.assertContains(r, o.folio)

    def test_cliente_sin_compras_no_la_pinta(self):
        self.client.force_login(self.gerente)
        r = self.client.get(reverse("djangom_contactos:detalle", args=[self.cliente.pk]))
        self.assertNotContains(r, "?pestana=compras")  # la condición de la sección la oculta
        r = self.client.get(reverse("djangom_contactos:detalle", args=[self.cliente.pk]), {"pestana": "compras"})
        self.assertNotContains(r, "Nueva orden")


class BusquedaNormalizadaTest(BusquedaNormalizada, Base):
    """Banco de carga 2026-10-31: el listado de órdenes recalculaba el folio y los datos del proveedor sin acentos en
    cada fila. Ahora busca en OrdenCompra.busqueda y en «proveedor__busqueda_fiscal» (nombre, nombre comercial y RFC,
    como antes; consejo 2026-10-31: «proveedor__busqueda» traía también el correo)."""

    def test_mismos_resultados_y_sin_calculo_por_fila(self):
        from djangom.compras.vistas import CAMPOS_BUSQUEDA, filtrar_ordenes

        una = self.orden()
        otra = self.orden(proveedor=self.otro_proveedor)
        antes = ["folio", "proveedor__nombre", "proveedor__nombre_comercial", "proveedor__rfc"]
        consultas = [una.folio, "PROVEEDORA", "otr030303", f"{otra.folio} otra", f"{una.folio} otra", "nada"]
        self.assertMismosResultados(OrdenCompra.objects.all(), antes, CAMPOS_BUSQUEDA, consultas)
        self.assertEqual(list(filtrar_ordenes(self.gerente, {"q": "proveedora EJEMPLO"})[0]), [una])
        self.assertSinCalculoPorFila(filtrar_ordenes(self.gerente, {"q": "otra"})[0])
