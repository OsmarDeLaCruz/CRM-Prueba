"""djangom.pos: casos dorados de los dos cálculos de dinero, puros y sin base. Nuevo, sin proyecto de origen."""

from decimal import Decimal as D

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase

from djangom.pos.corte import Recibido, calcular_corte, repartir_cobro


class RepartirTests(SimpleTestCase):
    def casos(self, total, recibidos):
        reparto = repartir_cobro(D(total), [Recibido(f, D(m)) for f, m in recibidos])
        return [(c.forma, c.monto) for c in reparto.cobros], reparto.cambio

    def test_efectivo_exacto(self):
        self.assertEqual(self.casos("116", [("01", "116")]), ([("01", D("116"))], D("0")))

    def test_efectivo_con_cambio(self):
        self.assertEqual(self.casos("116.50", [("01", "200")]), ([("01", D("116.50"))], D("83.50")))

    def test_tarjeta_y_efectivo_con_cambio(self):
        cobros, cambio = self.casos("300", [("04", "100"), ("01", "500")])
        self.assertEqual(cobros, [("01", D("200")), ("04", D("100"))])
        self.assertEqual(cambio, D("300"))

    def test_dos_tarjetas_sin_efectivo(self):
        cobros, cambio = self.casos("300", [("04", "100"), ("28", "200")])
        self.assertEqual(cobros, [("04", D("100")), ("28", D("200"))])
        self.assertEqual(cambio, D("0"))

    def test_efectivo_de_sobra_cuando_la_tarjeta_cubre_todo_es_todo_cambio(self):
        self.assertEqual(self.casos("100", [("04", "100"), ("01", "20")]), ([("04", D("100"))], D("20")))

    def test_dos_efectivos_se_juntan(self):
        self.assertEqual(self.casos("150", [("01", "100"), ("01", "100")]), ([("01", D("150"))], D("50")))

    def test_venta_en_cero_no_cobra(self):
        self.assertEqual(self.casos("0", []), ([], D("0")))

    def test_no_alcanza(self):
        with self.assertRaisesMessage(ValidationError, "Faltan $16.00"):
            self.casos("116", [("01", "100")])

    def test_la_tarjeta_no_da_cambio(self):
        with self.assertRaisesMessage(ValidationError, "solo el efectivo da cambio"):
            self.casos("100", [("04", "120")])

    def test_la_forma_principal_es_la_de_mayor_monto(self):
        reparto = repartir_cobro(D("300"), [Recibido("01", D("100")), Recibido("04", D("200"))])
        self.assertEqual(reparto.principal, "04")


class CorteTests(SimpleTestCase):
    def test_turno_sin_nada_espera_el_fondo(self):
        corte = calcular_corte(D("500"), [], [])
        self.assertEqual([(x.forma, x.esperado) for x in corte.lineas], [("01", D("500"))])
        self.assertIsNone(corte.diferencia)

    def test_corte_completo(self):
        """Fondo 500; efectivo: cobros 232 y 100, devolución 50, entrada 200, retiro 300. Tarjeta: 400 y reverso de 150."""
        corte = calcular_corte(
            D("500"),
            [("01", D("232")), ("01", D("100")), ("01", D("-50")), ("04", D("400")), ("04", D("-150"))],
            [("entrada", D("200")), ("retiro", D("300"))],
            {"01": D("680"), "04": D("250")},
        )
        efectivo, tarjeta = corte.lineas
        self.assertEqual(
            (
                efectivo.forma,
                efectivo.fondo,
                efectivo.cobros,
                efectivo.devoluciones,
                efectivo.entradas,
                efectivo.retiros,
            ),
            ("01", D("500"), D("332"), D("50"), D("200"), D("300")),
        )
        self.assertEqual(efectivo.esperado, D("682"))
        self.assertEqual(efectivo.diferencia, D("-2"))
        self.assertEqual((tarjeta.forma, tarjeta.esperado, tarjeta.diferencia), ("04", D("250"), D("0")))
        self.assertEqual((corte.esperado, corte.contado, corte.diferencia), (D("932"), D("930"), D("-2")))

    def test_el_fondo_y_los_movimientos_solo_tocan_el_efectivo(self):
        corte = calcular_corte(D("100"), [("03", D("50"))], [("retiro", D("40"))])
        self.assertEqual(corte.linea("01").esperado, D("60"))
        self.assertEqual(corte.linea("03").esperado, D("50"))

    def test_una_forma_sin_esperado_que_se_cuenta_es_sobrante(self):
        corte = calcular_corte(D("0"), [], [], {"01": D("0"), "03": D("10")})
        self.assertEqual(corte.linea("03").diferencia, D("10"))
        self.assertEqual(corte.diferencia, D("10"))

    def test_otra_forma_de_efectivo(self):
        corte = calcular_corte(D("10"), [], [], efectivo="28")
        self.assertEqual(corte.lineas[0].forma, "28")
        self.assertEqual(corte.lineas[0].esperado, D("10"))
