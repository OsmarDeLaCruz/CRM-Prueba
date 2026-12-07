"""Ventas solo ve las órdenes de compra y remisiones ligadas a sus ventas, y nunca los costos del proveedor."""

from decimal import Decimal as D

from django.urls import reverse
from django.utils import timezone
from djangom.compras.models import PartidaRecepcion

from abasto import servicios as compras
from abasto.models import Autorizador, FichaOrdenCompra, FichaProveedor
from comercial import servicios as comercial
from nucleo.models import AjustePermisos
from nucleo.tests import fabrica
from nucleo.tests.base import Base
from operacion import servicios as operacion
from operacion.models import Remision

COSTO = "30070"
NO_LA_ENCONTRAMOS = 404


class Datos(Base):
    def setUp(self):
        self.coe = fabrica.razon("COE")
        self.cliente = fabrica.cliente()
        self.proveedor = fabrica.proveedor()
        self.producto = fabrica.producto("00-7001-01", precio="1500", costo=COSTO, existencia=20)
        self.direccion = self.usuario("direccion", "dir@prueba.mx")
        self.vendedor = self.usuario("ventas", "suyo@prueba.mx")
        self.otro = self.usuario("ventas", "otro@prueba.mx")
        self.ot_suya = self.ot(self.vendedor)
        self.ot_ajena = self.ot(self.otro)
        self.oc_suya = self.oc(self.ot_suya)
        self.oc_ajena = self.oc(self.ot_ajena)
        self.rem_suya = self.remision(self.vendedor)
        self.rem_ajena = self.remision(self.otro)
        # La firma de recibido solo existe después de la salida.
        operacion.confirmar_salida(self.rem_suya, self.direccion)
        operacion.confirmar_salida(self.rem_ajena, self.direccion)
        self.client.force_login(self.vendedor)

    def ot(self, vendedor):
        return operacion.crear_ot(vendedor, razon_social=self.coe,
                                  datos={"cliente": self.cliente, "descripcion": "Ensamble"})  # fmt: skip

    def oc(self, ot):
        solicitud = compras.crear_solicitud(self.direccion, razon_social=self.coe, orden_trabajo=ot,
                                            partidas=[{"producto": self.producto, "cantidad": 2}])  # fmt: skip
        compras.cambiar_estado_solicitud(solicitud, self.direccion, "autorizada")
        return compras.oc_desde_solicitudes(self.direccion, razon_social=self.coe, proveedor=self.proveedor,
                                            solicitudes=[solicitud])  # fmt: skip

    def remision(self, vendedor):
        return operacion.guardar_remision(None, vendedor, razon_social=self.coe,
                                          datos={"cliente": self.cliente, "tipo": "venta"},
                                          partidas=[{"producto": self.producto, "cantidad": 1,
                                                     "precio_unitario": "1500"}])  # fmt: skip

    def buscar(self, q) -> list[str]:
        respuesta = self.client.get(reverse("djangom_paleta:buscar"), {"q": q})
        return [r["titulo"] for g in respuesta.json()["grupos"] for r in g["resultados"]]


class OrdenesDeCompra(Datos):
    def test_listado_y_excel_solo_lo_suyo(self):
        r = self.client.get(reverse("compras:ordenes"))
        self.assertContains(r, self.oc_suya.folio)
        self.assertNotContains(r, self.oc_ajena.folio)
        self.assertNotContains(r, "60,140")
        r = self.client.get(reverse("compras:ordenes_exportar"))
        self.assertEqual(r.status_code, 200)

    def test_excel_sin_ajenas_ni_montos(self):
        from io import BytesIO

        from openpyxl import load_workbook

        r = self.client.get(reverse("compras:ordenes_exportar"))
        celdas = [str(c) for fila in load_workbook(BytesIO(r.content)).active.values for c in fila if c is not None]
        self.assertIn(self.oc_suya.folio, celdas)
        self.assertNotIn(self.oc_ajena.folio, celdas)
        for columna in ("Subtotal", "IVA", "Total"):
            self.assertNotIn(columna, celdas)

    def test_ajena_no_la_encontramos(self):
        for nombre in ("compras:orden_detalle", "compras:orden_pdf"):
            url = reverse(nombre, args=[self.oc_ajena.pk])
            self.assertEqual(self.client.get(url).status_code, NO_LA_ENCONTRAMOS, nombre)

    def test_la_correccion_de_costo_al_recibir_no_llega_al_vendedor(self):
        from djangom.auditoria import Evento, registrar

        registrar(self.oc_suya, self.direccion, Evento.NOTA, datos={"costo_factura": "32000"},
                  nota="Recepción 1: el costo de «Bomba» pasó de $30,070.00 a $32,000.00.")  # fmt: skip
        r = self.client.get(reverse("compras:orden_detalle", args=[self.oc_suya.pk]))
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, "32,000.00")

    def test_sin_permiso_de_proveedores_no_hay_enlace_a_la_ficha(self):
        r = self.client.get(reverse("compras:orden_detalle", args=[self.oc_suya.pk]))
        self.assertNotContains(r, reverse("catalogos:proveedor_detalle", args=[self.oc_suya.proveedor_id]))

    def test_el_pdf_de_la_oc_acomoda_las_condiciones_en_renglones(self):
        r = self.client.get(reverse("compras:orden_pdf", args=[self.oc_suya.pk]), {"html": 1})
        self.assertContains(r, ".dm-doc-caja dl")

    def test_ficha_suya_sin_costos(self):
        r = self.client.get(reverse("compras:orden_detalle", args=[self.oc_suya.pk]))
        self.assertContains(r, self.oc_suya.folio)
        for monto in (self.oc_suya.total, self.oc_suya.subtotal, D(COSTO)):
            self.assertNotContains(r, f"{monto:,.2f}")
        self.assertNotContains(r, "Importe")

    def test_pdf_suyo_sin_costos(self):
        r = self.client.get(reverse("compras:orden_pdf", args=[self.oc_suya.pk]), {"html": 1})
        self.assertContains(r, self.oc_suya.folio)
        self.assertNotContains(r, f"{D(COSTO):,.2f}")
        self.assertNotContains(r, "Importe con letra")
        self.assertNotContains(r, "Subtotal")

    def test_historial_sin_total_ni_cotizacion_del_proveedor(self):
        FichaOrdenCompra.objects.filter(pk=self.oc_suya.pk).update(referencia_cotizacion_proveedor="COT-PROV-9")
        from djangom.auditoria import Evento, registrar

        registrar(self.oc_suya, self.direccion, Evento.CAMPO, {"total": ["71111.00", "72222.00"]})
        r = self.client.get(reverse("compras:orden_detalle", args=[self.oc_suya.pk]))
        self.assertNotContains(r, "71111")
        self.assertNotContains(r, "COT-PROV-9")

    def test_ligada_por_solicitud_sin_ot_en_la_ficha(self):
        FichaOrdenCompra.objects.filter(pk=self.oc_suya.pk).update(orden_trabajo=None)
        self.assertEqual(self.client.get(reverse("compras:orden_detalle", args=[self.oc_suya.pk])).status_code, 200)

    def test_ligada_por_cotizacion(self):
        cot = comercial.guardar_cotizacion(None, self.vendedor, razon_social=self.coe, datos={"cliente": self.cliente},
                                           partidas=[{"producto": self.producto, "cantidad": 1}])  # fmt: skip
        FichaOrdenCompra.objects.filter(pk=self.oc_ajena.pk).update(cotizacion=cot)
        self.assertEqual(self.client.get(reverse("compras:orden_detalle", args=[self.oc_ajena.pk])).status_code, 200)

    def test_paleta(self):
        self.assertIn(self.oc_suya.folio, self.buscar(self.oc_suya.folio))
        self.assertNotIn(self.oc_ajena.folio, self.buscar(self.oc_ajena.folio))

    def test_ot_y_solicitud_ajenas_no_la_encontramos(self):
        for nombre in ("operacion:ot_detalle", "operacion:ot_pdf"):
            url = reverse(nombre, args=[self.ot_ajena.pk])
            self.assertEqual(self.client.get(url).status_code, NO_LA_ENCONTRAMOS, nombre)
        solicitud = self.ot_ajena.solicitudes_compra.get()
        url = reverse("compras:solicitud_detalle", args=[solicitud.pk])
        self.assertEqual(self.client.get(url).status_code, NO_LA_ENCONTRAMOS)

    def test_ot_y_solicitud_suyas_se_ven_y_las_ajenas_no_salen_en_listas_ni_paleta(self):
        suya = self.ot_suya.solicitudes_compra.get()
        ajena = self.ot_ajena.solicitudes_compra.get()
        r = self.client.get(reverse("operacion:ordenes_trabajo"))
        self.assertContains(r, self.ot_suya.folio)
        self.assertNotContains(r, self.ot_ajena.folio)
        r = self.client.get(reverse("compras:solicitudes"))
        self.assertContains(r, suya.folio)
        self.assertNotContains(r, ajena.folio)
        self.assertIn(self.ot_suya.folio, self.buscar(self.ot_suya.folio))
        self.assertNotIn(self.ot_ajena.folio, self.buscar(self.ot_ajena.folio))
        self.assertEqual(self.client.get(reverse("operacion:ot_detalle", args=[self.ot_suya.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse("compras:solicitud_detalle", args=[suya.pk])).status_code, 200)

    def test_el_tablero_de_taller_solo_muestra_sus_ot(self):
        r = self.client.get(reverse("operacion:ot_taller"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, self.ot_suya.folio)
        self.assertNotContains(r, self.ot_ajena.folio)

    def test_la_solicitud_nueva_solo_ofrece_sus_ot(self):
        r = self.client.get(reverse("compras:solicitud_nueva"))
        self.assertContains(r, self.ot_suya.folio)
        self.assertNotContains(r, self.ot_ajena.folio)

    def test_compras_por_proveedor_prohibido(self):
        r = self.client.get(reverse("reportes:reporte", args=["compras-proveedor"]))
        self.assertEqual(r.status_code, 403)
        self.assertNotContains(self.client.get(reverse("reportes:inicio")), "Compras por proveedor")

    def test_alcance_total_no_cambia(self):
        for rol in ("direccion", "compras"):
            with self.subTest(rol):
                self.client.force_login(self.usuario(rol, f"{rol}2@prueba.mx"))
                r = self.client.get(reverse("compras:orden_detalle", args=[self.oc_ajena.pk]))
                self.assertContains(r, f"{D(COSTO):,.2f}")
                self.assertContains(self.client.get(reverse("compras:ordenes")), self.oc_ajena.folio)
                html = self.client.get(reverse("compras:orden_pdf", args=[self.oc_ajena.pk]), {"html": 1})
                self.assertContains(html, "Subtotal")
                r = self.client.get(reverse("reportes:reporte", args=["compras-proveedor"]))
                self.assertEqual(r.status_code, 200)


class RecepcionSinCostos(Datos):
    def setUp(self):
        super().setUp()
        AjustePermisos.objects.create(usuario=self.vendedor, banderas={"recibir_compra": True})
        Autorizador.objects.create(usuario=self.direccion)
        FichaProveedor.objects.create(contacto=self.proveedor, descuento_fijo=D("10"))
        self.orden = self.oc(self.ot_suya)
        compras.autorizar_oc(self.orden, self.direccion)
        compras.enviar_oc(self.orden, self.direccion)
        self.partida = self.orden.partidas.get()
        self.url = reverse("compras:orden_recibir", args=[self.orden.pk])

    def test_ventas_no_ve_costo_ni_descuento(self):
        r = self.client.get(self.url)
        self.assertContains(r, f'name="cantidad_{self.partida.pk}"')
        self.assertNotContains(r, f'name="costo_{self.partida.pk}"')
        for texto in ("Costo unitario", "de descuento", "costo que captures", "30070", "30,070"):
            self.assertNotContains(r, texto)

    def test_el_costo_que_mande_ventas_se_ignora(self):
        r = self.client.post(self.url, {
            "fecha": timezone.localdate().isoformat(), "medio": "paqueteria", f"cantidad_{self.partida.pk}": "2",
            f"costo_{self.partida.pk}": "1",
        })  # fmt: skip
        self.assertEqual(r.status_code, 302)
        self.assertEqual(PartidaRecepcion.objects.get(partida=self.partida).costo_unitario, D("27063"))

    def test_quien_ve_costos_los_sigue_capturando(self):
        self.client.force_login(self.direccion)
        r = self.client.get(self.url)
        self.assertContains(r, f'name="costo_{self.partida.pk}"')
        self.assertContains(r, "de descuento")


class Remisiones(Datos):
    def test_listado_tablas_y_excel_solo_lo_suyo(self):
        r = self.client.get(reverse("operacion:remisiones"))
        self.assertContains(r, self.rem_suya.folio)
        self.assertNotContains(r, self.rem_ajena.folio)
        from io import BytesIO

        from openpyxl import load_workbook

        r = self.client.get(reverse("operacion:remisiones_exportar"))
        celdas = [str(c) for fila in load_workbook(BytesIO(r.content)).active.values for c in fila if c is not None]
        self.assertIn(self.rem_suya.folio, celdas)
        self.assertNotIn(self.rem_ajena.folio, celdas)

    def test_ajena_no_la_encontramos(self):
        for nombre in ("remision_detalle", "remision_pdf"):
            url = reverse(f"operacion:{nombre}", args=[self.rem_ajena.pk])
            self.assertEqual(self.client.get(url).status_code, NO_LA_ENCONTRAMOS, nombre)

    def test_guardar_recepcion_solo_en_lo_suyo(self):
        detalle = self.client.get(reverse("operacion:remision_detalle", args=[self.rem_suya.pk]))
        self.assertContains(detalle, "Guardar recepción")
        url = reverse("operacion:remision_recibido", args=[self.rem_ajena.pk])
        self.assertEqual(self.client.post(url, {"recibido_por": "Fulano"}).status_code, NO_LA_ENCONTRAMOS)
        self.rem_ajena.refresh_from_db()
        self.assertEqual(self.rem_ajena.recibido_por, "")
        url = reverse("operacion:remision_recibido", args=[self.rem_suya.pk])
        self.client.post(url, {"recibido_por": "Fulano"})
        self.rem_suya.refresh_from_db()
        self.assertEqual(self.rem_suya.recibido_por, "Fulano")

    def test_paleta_ot_y_cliente(self):
        self.assertNotIn(self.rem_ajena.folio, self.buscar(self.rem_ajena.folio))
        self.assertIn(self.rem_suya.folio, self.buscar(self.rem_suya.folio))
        rem = operacion.guardar_remision(None, self.otro, razon_social=self.coe,
                                         datos={"cliente": self.cliente, "tipo": "venta", "orden_trabajo": self.ot_ajena},
                                         partidas=[{"producto": self.producto, "cantidad": 1}])  # fmt: skip
        # La OT ajena ya no se abre, así que su remisión tampoco se asoma por ahí.
        self.assertEqual(self.client.get(reverse("operacion:ot_detalle", args=[self.ot_ajena.pk])).status_code,
                         NO_LA_ENCONTRAMOS)  # fmt: skip
        self.assertNotIn(rem.folio, self.buscar(rem.folio))
        r = self.client.get(reverse("catalogos:cliente_detalle", args=[self.cliente.pk]), {"pestana": "remisiones"})
        self.assertContains(r, self.rem_suya.folio)
        self.assertNotContains(r, self.rem_ajena.folio)

    def test_ligada_por_ot_de_su_venta_aunque_la_capture_otro(self):
        rem = operacion.guardar_remision(None, self.direccion, razon_social=self.coe,
                                         datos={"cliente": self.cliente, "tipo": "venta", "orden_trabajo": self.ot_suya},
                                         partidas=[{"producto": self.producto, "cantidad": 1}])  # fmt: skip
        self.assertEqual(self.client.get(reverse("operacion:remision_detalle", args=[rem.pk])).status_code, 200)

    def test_no_remisiona_lo_ajeno(self):
        self.assertEqual(self.client.get(reverse("operacion:remision_nueva"), {"ot": self.ot_ajena.pk}).status_code,
                         NO_LA_ENCONTRAMOS)  # fmt: skip
        self.assertEqual(self.client.get(reverse("operacion:remision_nueva"), {"ot": self.ot_suya.pk}).status_code, 200)
        cot = comercial.guardar_cotizacion(None, self.otro, razon_social=self.coe, datos={"cliente": self.cliente},
                                           partidas=[{"producto": self.producto, "cantidad": 1}])  # fmt: skip
        self.assertEqual(self.client.get(reverse("operacion:remision_nueva"), {"cotizacion": cot.pk}).status_code,
                         NO_LA_ENCONTRAMOS)  # fmt: skip

    def test_prestamos_vencidos_del_inicio_solo_lo_suyo(self):
        from datetime import timedelta

        ayer = timezone.localdate() - timedelta(days=1)
        Remision.objects.filter(pk=self.rem_ajena.pk).update(tipo="prestamo", fecha_limite_devolucion=ayer)
        from types import SimpleNamespace

        from nucleo.vistas_inicio import cifras

        peticion = SimpleNamespace(user=self.vendedor, session={})
        prestamos = next(c for c in cifras(peticion) if c.titulo == "Préstamos vencidos")
        self.assertEqual(prestamos.valor, "0")

    def test_alcance_total_no_cambia(self):
        for rol in ("direccion", "administracion", "almacen"):
            with self.subTest(rol):
                self.client.force_login(self.usuario(rol, f"{rol}2@prueba.mx"))
                self.assertContains(self.client.get(reverse("operacion:remisiones")), self.rem_ajena.folio)
                r = self.client.get(reverse("operacion:remision_detalle", args=[self.rem_ajena.pk]))
                self.assertContains(r, "Guardar recepción")
