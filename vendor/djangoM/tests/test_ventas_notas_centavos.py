"""djangom.ventas.calculo_nota: los centavos de una nota tras cancelar otra y en la nota que cierra con redondeo «documento».
Hallazgos del consejo del 2026-11-06: montos negativos, y la diferencia caía en un impuesto a tasa 0."""

from django.test import SimpleTestCase

from djangom.ventas.calculo_nota import TRASLADO, Impuesto, Renglon, Totales, acumular, calcular_nota, prorratear
from tests.pagos_base import D
from tests.test_ventas_notas import renglon


def tasa_cero(cantidad, importe) -> Renglon:
    impuesto = Impuesto(TRASLADO, "002", "Tasa", "0.000000", D(importe), D("0.00"))
    return Renglon(D(cantidad), D(importe), D("0"), (impuesto,))


def exenta(cantidad, importe) -> Renglon:
    impuesto = Impuesto(TRASLADO, "002", "Exento", "", D(importe), None)
    return Renglon(D(cantidad), D(importe), D("0"), (impuesto,))


def montos(r: Renglon) -> list:
    return [r.importe, r.descuento] + [m for i in r.impuestos for m in (i.base, i.importe) if m is not None]


def devolver(vendido, cantidades) -> list[Renglon]:
    hechas: list[Renglon] = []
    for cantidad in cantidades:
        hechas.append(prorratear(vendido, acumular(hechas), D(cantidad)))
    return hechas


class CancelarUnaIntermediaDorado(SimpleTestCase):
    def test_sin_montos_negativos_y_llega_exacto_al_total(self):
        vendido = renglon("3", "30.00", "0.02", iva="0.02", base="29.98")
        primera, segunda, tercera = devolver(vendido, ["1", "1", "1"])
        self.assertEqual(segunda.descuento, D("0.00"))
        # Sin la segunda, cancelada, van 2 de 3 con 0.02 de descuento; lo proporcional de 2.1 es 0.01.
        vigentes = [primera, tercera]
        cuarta = prorratear(vendido, acumular(vigentes), D("0.1"))
        self.assertEqual(cuarta.descuento, D("0.00"))
        self.assertTrue(all(m >= 0 for m in montos(cuarta)), montos(cuarta))
        ultima = prorratear(vendido, acumular([*vigentes, cuarta]), D("0.9"))
        self.assertTrue(all(m >= 0 for m in montos(ultima)), montos(ultima))
        total = acumular([*vigentes, cuarta, ultima])
        self.assertEqual((total.importe, total.descuento, total.traslados), (D("30.00"), D("0.02"), D("0.02")))

    def test_con_montos_normales_y_una_cantidad_muy_chica(self):
        vendido = renglon("7", "100.00")
        vigentes = [h for h in devolver(vendido, ["1"] * 7) if h.importe == D("14.29")][:3]
        self.assertEqual(sum(h.importe for h in vigentes), D("42.87"))
        chica = prorratear(vendido, acumular(vigentes), D("0.0001"))
        self.assertEqual(chica.importe, D("0.00"))

    def test_la_nota_no_se_rechaza_por_el_centavo_que_ya_iba_adelantado(self):
        vendidos = {1: renglon("3", "0.02")}
        primera, _, tercera = devolver(vendidos[1], ["1", "1", "1"])
        ya = {1: acumular([primera, tercera])}
        acreditado = Totales(D("0.02"), D("0"), D("0"), D("0"), D("0.02"))
        nota = calcular_nota(vendidos, ya, {1: D("0.1")}, documento=Totales(total=D("0.02")), acreditado=acreditado)
        self.assertEqual(nota.renglones[1].importe, D("0.00"))


class CierreDocumentoDorado(SimpleTestCase):
    def test_la_tasa_cero_no_recibe_la_diferencia(self):
        vendidos = {1: renglon("1", "10.00", iva="1.60"), 2: tasa_cero("1", "10.00")}
        documento = Totales(D("20.00"), D("0"), D("1.59"), D("0"), D("21.59"))
        nota = calcular_nota(vendidos, {}, {1: D("1"), 2: D("1")}, documento=documento, acreditado=Totales())
        self.assertEqual(nota.renglones[2].traslados, D("0.00"))
        self.assertEqual(nota.renglones[1].traslados, D("1.59"))
        self.assertEqual(nota.totales, documento)

    def test_ningun_impuesto_queda_negativo(self):
        vendidos = {1: renglon("1", "10.00", iva="1.60"), 2: renglon("1", "0.05", iva="0.01")}
        documento = Totales(D("10.05"), D("0"), D("1.58"), D("0"), D("11.63"))
        nota = calcular_nota(vendidos, {}, {1: D("1"), 2: D("1")}, documento=documento, acreditado=Totales())
        self.assertEqual((nota.renglones[1].traslados, nota.renglones[2].traslados), (D("1.57"), D("0.01")))
        self.assertEqual(nota.totales, documento)

    def test_si_la_ultima_solo_trae_exentas_el_encabezado_cuadra_y_las_partidas_no_se_tocan(self):
        vendidos = {1: renglon("1", "10.00", iva="1.60"), 2: exenta("1", "10.00")}
        documento = Totales(D("20.00"), D("0"), D("1.61"), D("0"), D("21.61"))
        primera = calcular_nota(vendidos, {}, {1: D("1")}, documento=documento, acreditado=Totales())
        self.assertEqual(primera.totales.total, D("11.60"))
        ultima = calcular_nota(vendidos, {1: primera.renglones[1]}, {2: D("1")}, documento=documento,
                               acreditado=primera.totales)  # fmt: skip
        self.assertIsNone(ultima.renglones[2].impuestos[0].importe)
        t = ultima.totales
        self.assertEqual((t.subtotal, t.traslados, t.total), (D("10.00"), D("0.01"), D("10.01")))
        self.assertEqual(t.subtotal - t.descuento + t.traslados - t.retenciones, t.total)

    def test_lo_ya_acreditado_de_mas_no_da_impuesto_negativo_en_el_encabezado(self):
        vendidos = {1: renglon("1", "10.00", iva="1.60"), 2: exenta("1", "10.00")}
        documento = Totales(D("20.00"), D("0"), D("1.59"), D("0"), D("21.59"))
        primera = calcular_nota(vendidos, {}, {1: D("1")}, documento=documento, acreditado=Totales())
        ultima = calcular_nota(vendidos, {1: primera.renglones[1]}, {2: D("1")}, documento=documento,
                               acreditado=primera.totales)  # fmt: skip
        self.assertEqual(ultima.totales.traslados, D("0"))
        self.assertEqual(ultima.totales.total, D("9.99"))
