"""Casos dorados de comisiones, confirmación de costos y cierre de periodo."""

from decimal import Decimal as D

from django.core.exceptions import ValidationError
from django.utils import timezone

from comercial import servicios as comercial
from finanzas import servicios as s
from finanzas.models import Comision, CostoVenta, EsquemaComision, EstadoComision, Momento, TipoEsquema
from nucleo.tests import fabrica
from nucleo.tests.base import Base


class MontoComision(Base):
    def test_casos_dorados(self):
        venta = EsquemaComision(tipo=TipoEsquema.VENTA, porcentaje=D("3"))
        utilidad = EsquemaComision(tipo=TipoEsquema.UTILIDAD, porcentaje_utilidad=D("10"))
        mixto = EsquemaComision(tipo=TipoEsquema.MIXTO, porcentaje=D("3"), porcentaje_utilidad=D("10"))
        self.assertEqual(s.monto_comision(venta, D("10000"), None), ("venta", D("3"), D("10000.00"), D("300.00")))
        self.assertIsNone(s.monto_comision(utilidad, D("10000"), None))
        self.assertEqual(s.monto_comision(utilidad, D("10000"), D("4000")),
                         ("utilidad", D("10"), D("4000.00"), D("400.00")))  # fmt: skip
        self.assertEqual(s.monto_comision(mixto, D("10000"), D("4000")), ("mixta", D("7.00"), D("10000.00"), D("700.00")))
        self.assertEqual(s.monto_comision(venta, D("333.33"), None)[3], D("10.00"))


class Costos(Base):
    def setUp(self):
        self.u = self.usuario("ventas")
        self.d = self.usuario("direccion", "direccion@prueba.mx")
        self.p = fabrica.producto("00-1030-55", precio="1000", costo="600", existencia=5)
        cot = comercial.guardar_cotizacion(None, self.u, razon_social=fabrica.razon(), datos={"cliente": fabrica.cliente()},
                                           partidas=[{"producto": self.p, "cantidad": 2}])  # fmt: skip
        self.cot = comercial.cambiar_estado(cot, self.u, "enviada")

    def test_comision_al_facturar_y_utilidad_confirmada(self):
        EsquemaComision.objects.create(nombre="General", tipo=TipoEsquema.VENTA, porcentaje=D("2"))
        comercial.convertir(self.cot, self.u, oc_cliente="OC-5", acciones=[])
        costo = CostoVenta.objects.get()
        self.assertEqual((costo.ingreso, costo.costo_estimado), (D("2000.00"), D("1200.00")))
        comision = Comision.objects.get()
        self.assertEqual((comision.monto_comision, comision.periodo.day), (D("40.00"), 1))
        partida = costo.partidas.get()
        with self.assertRaises(ValidationError):
            s.confirmar_costos(costo, self.d, {partida.pk: ("-1", "")})
        costo = s.confirmar_costos(costo, self.d, {partida.pk: ("650", "Factura A-1")})
        self.assertEqual((costo.costo_real, costo.utilidad_real), (D("1300.00"), D("700.00")))
        self.assertEqual(Comision.objects.count(), 1)

    def test_comision_al_cobrar_y_cierre(self):
        EsquemaComision.objects.create(nombre="Utilidad", tipo=TipoEsquema.UTILIDAD, porcentaje_utilidad=D("10"),
                                       momento=Momento.COBRAR, vendedor=self.u)  # fmt: skip
        comercial.convertir(self.cot, self.u, oc_cliente="OC-5", acciones=[])
        costo = CostoVenta.objects.get()
        self.assertFalse(Comision.objects.exists())
        s.confirmar_costos(costo, self.d, {p.pk: ("600", "") for p in costo.partidas.all()})
        s.registrar_cobro(costo, self.d, monto=costo.total, fecha=timezone.localdate(), forma_pago="03")
        comision = Comision.objects.get()
        self.assertEqual(comision.monto_comision, D("80.00"))
        with self.assertRaises(ValidationError):
            s.cerrar_periodo(timezone.localdate(), self.d)
        with self.assertRaises(ValidationError):
            s.marcar_pagada(comision, self.d)
        Comision.objects.filter(pk=comision.pk).update(estado=EstadoComision.CONFIRMADA)
        self.assertEqual(s.marcar_pagada(comision, self.d).estado, EstadoComision.PAGADA)
