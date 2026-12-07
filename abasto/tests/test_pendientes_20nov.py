"""Pendientes del 20 de noviembre, bloque 5: facturas de proveedor en Compras (captura o XML, partidas, liga con orden y
recepción, comparación, pago con vencimiento), historial por proveedor y la pestaña «Compras» del producto."""

from datetime import date, timedelta
from decimal import Decimal as D

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from djangom.compras.models import EstadoFactura, FacturaProveedor

from abasto import servicios as s
from abasto import servicios_facturas as sf
from abasto.models import Autorizador, EstadoSolicitud, FichaProveedor, FichaRecepcion
from nucleo.tests import fabrica
from nucleo.tests.base import Base

# CFDI 4.0 escrito a mano, datos ficticios (el lector de djangoM no valida el sello): 10 piezas T-1 a $50 más IVA.
XML = """<?xml version="1.0" encoding="UTF-8"?>
<cfdi:Comprobante xmlns:cfdi="http://www.sat.gob.mx/cfd/4" xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" xmlns:tfd="http://www.sat.gob.mx/TimbreFiscalDigital" Version="4.0" Serie="A" Folio="1024" Fecha="2026-10-01T10:15:00" Sello="U2VsbG8=" FormaPago="99" NoCertificado="30001000000500003416" Certificado="Q2VydA==" SubTotal="500.00" Moneda="MXN" Total="580.00" TipoDeComprobante="I" Exportacion="01" MetodoPago="PPD" LugarExpedicion="44100">
  <cfdi:Emisor Rfc="PRV020202CD3" Nombre="PROVEEDORA DE EJEMPLO" RegimenFiscal="601"/>
  <cfdi:Receptor Rfc="{receptor}" Nombre="EMPRESA DE EJEMPLO" DomicilioFiscalReceptor="44100" RegimenFiscalReceptor="601" UsoCFDI="G01"/>
  <cfdi:Conceptos>
    <cfdi:Concepto ClaveProdServ="31161500" NoIdentificacion="T-1" Cantidad="10" ClaveUnidad="H87" Unidad="Pieza" Descripcion="Tornillo" ValorUnitario="50.00" Importe="500.00" ObjetoImp="02">
      <cfdi:Impuestos><cfdi:Traslados><cfdi:Traslado Base="500.00" Impuesto="002" TipoFactor="Tasa" TasaOCuota="0.160000" Importe="80.00"/></cfdi:Traslados></cfdi:Impuestos>
    </cfdi:Concepto>
  </cfdi:Conceptos>
  <cfdi:Impuestos TotalImpuestosTrasladados="80.00"><cfdi:Traslados><cfdi:Traslado Base="500.00" Impuesto="002" TipoFactor="Tasa" TasaOCuota="0.160000" Importe="80.00"/></cfdi:Traslados></cfdi:Impuestos>
  <cfdi:Complemento><tfd:TimbreFiscalDigital Version="1.1" UUID="6F1D2A3B-4C5D-4E6F-8A9B-0C1D2E3F4A5B" FechaTimbrado="2026-10-01T10:16:02" RfcProvCertif="SAT970701NN3" SelloCFD="U2VsbG8=" NoCertificadoSAT="30001000000500003456" SelloSAT="U2VsbG8="/></cfdi:Complemento>
</cfdi:Comprobante>"""


def xml(receptor="EMP010101AB2"):
    return SimpleUploadedFile("factura.xml", XML.format(receptor=receptor).encode(), content_type="text/xml")


class Facturas(Base):
    def setUp(self):
        self.coe, self.cdm = fabrica.razon("COE"), fabrica.razon("CDM")
        self.coe.rfc = "EMP010101AB2"
        self.coe.save()
        self.compras = self.usuario("compras", "compras@prueba.mx")
        self.jefe = self.usuario("direccion", "jefe@prueba.mx")
        Autorizador.objects.create(usuario=self.jefe, monto_maximo=D("100000"))
        self.proveedor = fabrica.proveedor("Proveedora de Ejemplo")
        self.proveedor.rfc = "PRV020202CD3"
        self.proveedor.save()
        self.tornillo = fabrica.producto("T-1", costo="50")
        fabrica.almacen()

    def orden(self, cantidad=10, razon=None):
        sol = s.crear_solicitud(self.compras, razon_social=razon or self.coe,
                                partidas=[{"producto": self.tornillo, "cantidad": cantidad}])  # fmt: skip
        sol = s.cambiar_estado_solicitud(sol, self.jefe, EstadoSolicitud.AUTORIZADA)
        oc = s.oc_desde_solicitudes(self.compras, razon_social=razon or self.coe, proveedor=self.proveedor,
                                    solicitudes=[sol])  # fmt: skip
        oc.partidas.update(costo_unitario=D("50"))
        s.autorizar_oc(oc, self.jefe)
        s.enviar_oc(oc, self.jefe)
        oc.refresh_from_db()
        return oc

    def capturada(self, ordenes=(), partidas=None, **datos):
        base = {"proveedor": self.proveedor, "folio": "B-77", "fecha": date.today(), "subtotal": "500", "total": "500"}
        return sf.registrar(self.compras, self.coe, {**base, **datos}, ordenes=ordenes,
                            partidas=partidas if partidas is not None else
                            [{"producto": self.tornillo, "cantidad": 10, "costo_unitario": 50}])  # fmt: skip

    # Alta

    def test_con_xml_se_llena_sola_con_partidas_y_no_se_repite_el_uuid(self):
        factura = sf.registrar(self.compras, self.coe, {}, xml=xml())
        self.assertEqual((factura.numero, factura.total, factura.proveedor), ("A-1024", D("580.00"), self.proveedor))
        self.assertEqual(factura.coebsa.razon_social, self.coe)
        partida = factura.partidas_coebsa.get()
        self.assertEqual((partida.producto, partida.cantidad, partida.costo_unitario), (self.tornillo, 10, 50))
        self.assertFalse([a for a in factura.avisos if "COMPRAS_RFC_EMPRESA" in a])
        with self.assertRaisesMessage(ValidationError, "ya está registrado"):
            sf.registrar(self.compras, self.coe, {}, xml=xml())

    def test_el_xml_tiene_que_ser_de_la_razon_social_elegida(self):
        with self.assertRaisesMessage(ValidationError, "no a COE"):
            sf.registrar(self.compras, self.coe, {}, xml=xml(receptor="OTR030303EF4"))
        with self.assertRaisesMessage(ValidationError, "no tiene RFC"):
            sf.registrar(self.compras, self.cdm, {}, xml=xml())

    def test_sin_orden_vence_a_los_dias_de_credito_del_proveedor(self):
        FichaProveedor.objects.create(contacto=self.proveedor, dias_credito=30)
        factura = self.capturada()
        self.assertEqual(factura.vencimiento, date.today() + timedelta(days=30))
        self.assertEqual(list(factura.ordenes.all()), [])

    def test_con_orden_liga_las_partidas_y_avisa_las_diferencias(self):
        oc = self.orden(cantidad=8)
        factura = self.capturada(ordenes=[oc], partidas=[{"producto": self.tornillo, "cantidad": 10, "costo_unitario": 55}])
        self.assertEqual(factura.partidas_coebsa.get().partida_compra, oc.partidas.get())
        self.assertTrue(any("se facturan 10 y se pidieron 8" in a for a in factura.avisos))
        self.assertTrue(any("cobra 55 por unidad" in a for a in factura.avisos))

    def test_una_orden_de_otra_empresa_no_se_liga(self):
        oc = self.orden(razon=self.cdm)
        with self.assertRaisesMessage(ValidationError, "es de otra razón social"):
            self.capturada(ordenes=[oc])

    # Recepción ligada (dos pasos) y comparación

    def test_la_recepcion_fisica_se_liga_a_la_factura_y_se_compara(self):
        oc = self.orden()
        factura = self.capturada()  # llegó antes que la mercancía, sin orden
        s.recibir_oc(oc, self.compras, {oc.partidas.get().pk: D("7")}, factura_registrada=factura)
        ficha = FichaRecepcion.objects.get()
        self.assertEqual((ficha.factura, ficha.factura_proveedor), (factura, "B-77"))
        self.assertIn(oc, factura.ordenes.all())
        sf.guardar_partidas(factura, [{"producto": self.tornillo, "cantidad": 10, "costo_unitario": 50}])
        fila = next(f for f in sf.comparativo(factura) if f["orden"])
        self.assertEqual((fila["pedido"], fila["recibido"], fila["facturado"]), (10, 7, 10))
        self.assertEqual(fila["diferencias"], [f"{oc.folio} · T-1: se recibieron 7 con esta factura y se facturan 10."])

    def test_una_factura_de_otro_proveedor_no_se_liga_a_la_recepcion(self):
        oc = self.orden()
        otro = fabrica.proveedor("Otro proveedor")
        factura = sf.registrar(self.compras, self.coe, {"proveedor": otro, "folio": "X1", "fecha": date.today(),
                                                         "total": "10", "subtotal": "10"})  # fmt: skip
        with self.assertRaisesMessage(ValidationError, "otro proveedor"):
            s.recibir_oc(oc, self.compras, {oc.partidas.get().pk: D("1")}, factura_registrada=factura)

    # Pantallas, pago e historial

    def test_lista_detalle_pago_y_vencida(self):
        factura = self.capturada(fecha=date.today() - timedelta(days=40), vencimiento=date.today() - timedelta(days=10))
        self.client.force_login(self.compras)
        lista = self.client.get(reverse("compras:facturas"), {"estado": "vencidas"})
        self.assertContains(lista, "B-77")
        self.assertContains(lista, "Vencida")
        url = reverse("compras:factura_pagar", args=[factura.pk])
        self.client.post(url, {"monto": "200", "fecha": date.today().isoformat()})
        factura.refresh_from_db()
        self.assertEqual(factura.estado, EstadoFactura.PAGADA_PARCIAL)
        detalle = self.client.get(reverse("compras:factura", args=[factura.pk]))
        self.assertContains(detalle, "Pagada en parte")
        self.assertContains(detalle, "Partidas contra la orden")

    def test_alta_desde_la_pantalla_con_xml(self):
        self.client.force_login(self.compras)
        r = self.client.post(reverse("compras:factura_nueva"), {
            "razon_social": self.coe.pk, "xml": xml(), "partidas-TOTAL_FORMS": "1", "partidas-INITIAL_FORMS": "0"})
        factura = FacturaProveedor.objects.get()
        self.assertRedirects(r, reverse("compras:factura", args=[factura.pk]), fetch_redirect_response=False)
        self.assertEqual(factura.partidas_coebsa.count(), 1)
        from djangom.adjuntos.servicios import adjuntos_de

        self.assertEqual([a.nombre for a in adjuntos_de(factura)], ["6F1D2A3B-4C5D-4E6F-8A9B-0C1D2E3F4A5B.xml"])

    def test_ventas_no_ve_facturas_de_proveedor(self):
        factura = self.capturada()
        self.client.force_login(self.usuario("ventas", "v@prueba.mx"))
        self.assertEqual(self.client.get(reverse("compras:facturas")).status_code, 403)
        self.assertEqual(self.client.get(reverse("compras:factura", args=[factura.pk])).status_code, 403)

    def test_historial_por_proveedor_y_su_excel(self):
        self.capturada()
        self.capturada(folio="B-78", partidas=[{"descripcion": "Flete", "cantidad": 1, "costo_unitario": 120}])
        self.client.force_login(self.compras)
        url = reverse("compras:historial_proveedor")
        r = self.client.get(url, {"proveedor": self.proveedor.pk, "periodo": "este_anio"})
        self.assertContains(r, "B-78")
        self.assertContains(r, "Flete")
        self.assertEqual(len(r.context["filas"]), 2)
        excel = self.client.get(url, {"proveedor": self.proveedor.pk, "periodo": "este_anio", "exportar": "xlsx"})
        self.assertEqual(excel.status_code, 200)
        self.assertIn("spreadsheet", excel["Content-Type"])

    def test_la_pestana_compras_del_producto_lleva_la_variacion(self):
        primera = self.orden()
        segunda = self.orden()
        segunda.partidas.update(costo_unitario=D("55"))
        self.client.force_login(self.compras)
        r = self.client.get(reverse("catalogos:producto_detalle", args=[self.tornillo.pk]), {"pestana": "compras"})
        self.assertContains(r, primera.folio)
        self.assertContains(r, "+10.0 %")
        self.client.force_login(self.usuario("ventas", "v2@prueba.mx"))
        r = self.client.get(reverse("catalogos:producto_detalle", args=[self.tornillo.pk]), {"pestana": "compras"})
        self.assertNotContains(r, primera.folio)
