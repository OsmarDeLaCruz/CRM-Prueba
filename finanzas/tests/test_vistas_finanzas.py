"""Pantallas de costos y comisiones: permisos por rol, empresa activa y las acciones."""

from datetime import date
from decimal import Decimal as D

from django.urls import reverse
from djangom.compras import servicios as compras

from abasto import servicios as abasto
from abasto.models import Autorizador
from almacen.models import FichaProducto
from comercial import servicios as comercial
from finanzas.models import Comision, CostoVenta, EsquemaComision, EstadoComision, EstadoRevision, TipoEsquema
from nucleo.empresa import SESION_EMPRESA
from nucleo.tests import fabrica
from nucleo.tests.base import Base


class Datos(Base):
    def setUp(self):
        EsquemaComision.objects.create(nombre="General", tipo=TipoEsquema.VENTA, porcentaje=D("2"))
        self.vendedor = self.usuario("ventas", "vendedor@prueba.mx")
        self.otro = self.usuario("ventas", "otro@prueba.mx")
        p = fabrica.producto("00-1030-55", precio="1000", costo="600", existencia=5)
        self.razon, self.ifb = fabrica.razon("COE"), fabrica.razon("IFB")
        self.costo = self._venta(self.vendedor, self.razon, p)
        self.costo_otro = self._venta(self.otro, self.ifb, p)

    def _venta(self, vendedor, razon, producto):
        cot = comercial.guardar_cotizacion(None, vendedor, razon_social=razon,
                                           datos={"cliente": fabrica.cliente(), "vendedor": vendedor},
                                           partidas=[{"producto": producto, "cantidad": 2}])  # fmt: skip
        cot = comercial.cambiar_estado(cot, vendedor, "enviada")
        comercial.convertir(cot, vendedor, oc_cliente="OC-1", acciones=[])
        return CostoVenta.objects.get(cotizacion_raiz=cot.raiz)


class CostoSugerido(Datos):
    """38526 sugería $120 con compras registradas a $114: bruto contra neto de descuento."""

    def setUp(self):
        super().setUp()
        self.entrar("direccion")
        self.pieza = self.costo.partidas.get().producto

    def comprar(self, costo="120", descuento="5", moneda="MXN", tipo_cambio="1", factura=None):
        compra = self.usuario("compras", "compras@prueba.mx")
        orden = abasto.guardar_oc(
            None, compra, {"proveedor": fabrica.proveedor(), "moneda": moneda, "tipo_cambio": D(tipo_cambio)},
            [compras.DatosPartida(producto=self.pieza, descripcion="Pieza", cantidad=D("2"), costo_unitario=D(costo),
                                  descuento_porcentaje=D(descuento))],
            {"razon_social": self.razon},
        )  # fmt: skip
        firma = self.usuario("direccion", "firma@prueba.mx")
        Autorizador.objects.get_or_create(usuario=firma)
        abasto.autorizar_oc(orden, firma)
        orden = abasto.enviar_oc(orden, compra)
        partida = orden.partidas.get()
        abasto.recibir_oc(orden, compra, {partida.pk: D("2")}, costos={partida.pk: factura} if factura else None)

    def sugerido(self):
        r = self.client.get(reverse("finanzas:costo_detalle", args=[self.costo.pk]))
        return r.context["filas"][0]["inicial"]

    def test_sale_de_lo_pagado_neto_de_descuento(self):
        self.comprar()
        self.assertEqual(self.sugerido(), D("114"))

    def test_la_factura_corregida_tambien(self):
        self.comprar(factura="200")
        self.assertEqual(self.sugerido(), D("190"))

    def test_sin_descuento_va_tal_cual(self):
        self.comprar(descuento="0")
        self.assertEqual(self.sugerido(), D("120"))

    def test_capturado_a_mano_despues_de_la_compra_no_se_descuenta(self):
        self.comprar()
        FichaProducto.objects.filter(producto=self.pieza).update(costo_ultimo=D("130"))
        self.assertEqual(self.sugerido(), D("130"))

    def test_sin_compras_toma_la_ficha(self):
        FichaProducto.objects.update_or_create(producto=self.pieza, defaults={"costo_ultimo": D("130")})
        self.assertEqual(self.sugerido(), D("130"))

    def test_comprado_en_otra_moneda_sigue_con_el_del_cierre(self):
        self.comprar(costo="10", moneda="USD", tipo_cambio="18")
        self.assertEqual(self.sugerido(), D("600"))

    def sin_costo_con_promedio(self, razon=None, ficha=None):
        """E2E2-EXI: promedio $150 por ajuste, sin compras y sin costo de catálogo."""
        pieza = fabrica.producto("00-EXI", precio="1000", costo="0")
        fabrica.existencia(pieza, razon or self.razon, 2, costo="150")
        if ficha is not None:
            FichaProducto.objects.create(producto=pieza, costo_ultimo=ficha)
        self.costo = self._venta(self.vendedor, self.razon, pieza)

    def test_sin_compras_cae_al_promedio_de_su_empresa(self):
        self.sin_costo_con_promedio()
        self.assertEqual(self.sugerido(), D("150"))

    def test_una_ficha_en_cero_no_tapa_el_promedio(self):
        self.sin_costo_con_promedio(ficha=D("0"))
        self.assertEqual(self.sugerido(), D("150"))

    def test_el_promedio_de_otra_empresa_no_cuenta(self):
        self.sin_costo_con_promedio(razon=self.ifb)
        self.assertEqual(self.sugerido(), D("0"))

    def test_venta_en_otra_moneda_no_toma_el_promedio_en_pesos(self):
        self.sin_costo_con_promedio()
        CostoVenta.objects.filter(pk=self.costo.pk).update(moneda="USD", tipo_cambio=D("18"))
        self.assertEqual(self.sugerido(), D("0"))


class Costos(Datos):
    def test_permisos(self):
        url = reverse("finanzas:costos")
        for rol, esperado in [("ventas", 403), ("taller", 403), ("compras", 403), ("administracion", 200)]:
            self.entrar(rol) if rol != "ventas" else self.client.force_login(self.vendedor)
            self.assertEqual(self.client.get(url).status_code, esperado, rol)
        self.client.force_login(self.usuario("cliente_portal"))
        self.assertIn(self.client.get(url).status_code, (302, 403))

    def test_listado_una_fila_por_venta_y_empresa(self):
        self.entrar("direccion")
        r = self.client.get(reverse("finanzas:costos"))
        self.assertContains(r, self.costo.documento_folio)
        self.assertEqual(r.context["cifras"]["pendientes"], 2)
        sesion = self.client.session
        sesion[SESION_EMPRESA] = self.ifb.pk
        sesion.save()
        r = self.client.get(reverse("finanzas:costos"))
        self.assertNotContains(r, f">{self.costo.documento_folio}<")
        self.assertEqual(self.client.get(reverse("finanzas:costo_detalle", args=[self.costo.pk])).status_code, 404)

    def test_compras_ya_no_entra_a_costos(self):
        """2026-11-13: las ventas por costear y sus costos son solo de Dirección y Administración."""
        self.entrar("compras")
        self.assertEqual(self.client.get(reverse("finanzas:costo_detalle", args=[self.costo.pk])).status_code, 403)
        r = self.client.post(reverse("finanzas:costo_confirmar", args=[self.costo.pk]), {})
        self.assertEqual(r.status_code, 403)

    def test_confirmar_y_cobrar(self):
        self.entrar("administracion")
        partida = self.costo.partidas.get()
        url = reverse("finanzas:costo_confirmar", args=[self.costo.pk])
        self.client.post(url, {f"costo_{partida.pk}": "-1"})
        self.costo.refresh_from_db()
        self.assertEqual(self.costo.estado_revision, EstadoRevision.PENDIENTE)
        r = self.client.post(url, {f"costo_{partida.pk}": "650", f"notas_{partida.pk}": "Factura A-1"})
        self.assertEqual(r.status_code, 302)
        self.costo.refresh_from_db()
        self.assertEqual((self.costo.estado_revision, self.costo.utilidad_real), ("confirmado", D("700.00")))
        self.client.post(reverse("finanzas:costo_cobro", args=[self.costo.pk]),
                         {"monto": str(self.costo.total), "fecha": date.today().isoformat(), "forma_pago": "03",
                          "grupo": "2f1b7c3e-8a51-4d6f-9a0e-1c2d3e4f5a6b"})  # fmt: skip
        self.costo.refresh_from_db()
        self.assertIsNotNone(self.costo.cobrada_en)


class Comisiones(Datos):
    def test_ventas_ve_solo_lo_suyo(self):
        self.client.force_login(self.vendedor)
        r = self.client.get(reverse("finanzas:comisiones"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, self.costo.documento_folio)
        self.assertNotContains(r, self.costo_otro.documento_folio)
        self.assertNotContains(r, "Esquemas")
        self.assertEqual(self.client.get(reverse("finanzas:esquemas")).status_code, 403)
        otra = Comision.objects.get(costo_venta=self.costo_otro)
        Comision.objects.filter(pk=otra.pk).update(estado=EstadoComision.CONFIRMADA)
        self.assertEqual(self.client.post(reverse("finanzas:comision_pagar", args=[otra.pk])).status_code, 403)

    def test_sin_acceso(self):
        for rol in ("compras", "taller", "almacen"):
            self.entrar(rol)
            self.assertEqual(self.client.get(reverse("finanzas:comisiones")).status_code, 403, rol)

    def test_excel_cerrar_y_pagar(self):
        self.entrar("direccion")
        r = self.client.get(reverse("finanzas:comisiones"), {"formato": "xlsx"})
        self.assertEqual(r["Content-Type"].split(";")[0],
                         "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")  # fmt: skip
        Comision.objects.update(periodo=date(2026, 1, 1))
        r = self.client.post(reverse("finanzas:comisiones_cerrar"), {"periodo": "2026-01-01"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(Comision.objects.filter(estado=EstadoComision.CONFIRMADA).count(), 2)
        c = Comision.objects.first()
        self.client.post(reverse("finanzas:comision_pagar", args=[c.pk]))
        c.refresh_from_db()
        self.assertEqual(c.estado, EstadoComision.PAGADA)
        r = self.client.get(reverse("finanzas:comisiones"), {"mes": "2026-01"})
        self.assertContains(r, "Cerrado")

    def test_esquemas(self):
        self.entrar("administracion")
        self.assertEqual(self.client.get(reverse("finanzas:esquema_nuevo")).status_code, 200)
        datos = {"nombre": "Otro general", "tipo": "porcentaje_venta", "momento": "facturar", "porcentaje": "3",
                 "porcentaje_utilidad": "0", "activo": "on"}
        r = self.client.post(reverse("finanzas:esquema_nuevo"), datos)
        self.assertEqual(r.status_code, 422)  # ya hay un general activo
        r = self.client.post(reverse("finanzas:esquema_nuevo"), {**datos, "vendedor": self.vendedor.pk})
        self.assertEqual(r.status_code, 302)
        self.assertTrue(EsquemaComision.objects.filter(vendedor=self.vendedor, activo=True).exists())
        self.assertContains(self.client.get(reverse("finanzas:esquemas")), "Otro general")
