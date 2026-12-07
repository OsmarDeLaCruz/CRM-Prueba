"""Casos dorados de nucleo.montos y formato de folios por razón social."""

from decimal import Decimal as D

from django.db import transaction
from django.test import TestCase

from nucleo.folios import folio, folio_cotizacion
from nucleo.montos import a_mxn, margen, montos
from nucleo.tests import fabrica


class Montos(TestCase):
    def test_iva_16(self):
        m = montos([(2, "100"), (1, "50.50")])
        self.assertEqual((m.subtotal, m.descuento, m.iva, m.total), (D("250.50"), D("0"), D("40.08"), D("290.58")))

    def test_descuento_porcentaje_por_partida(self):
        m = montos([(2, "100"), (1, "50.50")], descuento_porcentaje=10)
        self.assertEqual((m.subtotal, m.descuento, m.iva, m.total), (D("250.50"), D("25.05"), D("36.07"), D("261.52")))

    def test_sin_iva_y_tasa_8(self):
        self.assertEqual(montos([(3, "33.33")], aplica_iva=False).total, D("99.99"))
        self.assertEqual(montos([(1, "1000")], tasa_iva=8).iva, D("80.00"))

    def test_sin_lineas_en_cero(self):
        self.assertEqual(montos([]).total, D("0"))

    def test_a_mxn(self):
        self.assertEqual(a_mxn("100", "USD", "18.5"), D("1850.00"))
        self.assertEqual(a_mxn("10.005", "MXN"), D("10.01"))
        self.assertIsNone(a_mxn("100", "EUR", 0))

    def test_margen(self):
        self.assertEqual(margen("1000", "600"), D("40.00"))
        self.assertIsNone(margen("0", "5"))


class Folios(TestCase):
    def test_por_razon_social_y_anio(self):
        coe, cdm = fabrica.razon("COE"), fabrica.razon("CDM")
        with transaction.atomic():
            uno, dos = folio(coe, "orden_trabajo"), folio(coe, "orden_trabajo")
            otro = folio(cdm, "orden_trabajo")
            rem = folio(coe, "remision")
        anio = uno.split("-")[2]
        self.assertEqual(uno, f"COE-OT-{anio}-0001")
        self.assertEqual(dos, f"COE-OT-{anio}-0002")
        self.assertEqual(otro, f"CDM-OT-{anio}-0001")
        self.assertEqual(rem, f"COE-REM-{anio}-0001")

    def test_cotizacion_numerica(self):
        with transaction.atomic():
            self.assertEqual(folio_cotizacion(), "00001")
