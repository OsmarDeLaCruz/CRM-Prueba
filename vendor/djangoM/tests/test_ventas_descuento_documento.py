"""Descuento e IVA de todo el documento en ventas (T2-03, coebsa comercial/servicios.py:98-132: pisaba
`PartidaVenta.fiscal` con bulk_update tras guardar_borrador). Casos dorados del reparto al centavo."""

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase

from djangom import acciones
from djangom.ventas import notas, servicios
from djangom.ventas.calculo_documento import monto_objetivo, repartir

from .pagos_base import Base, D, partida

IVA_16 = {"objeto_impuesto": "02", "iva": "16", "ieps_tasa": None, "retiene_iva": None, "retiene_isr": None}


def montos(v):
    return (v.subtotal, v.descuento, v.traslados, v.total)


def descuentos(v):
    return list(v.partidas.values_list("descuento", flat=True))


class RepartoDorado(SimpleTestCase):
    def test_porcentaje_se_redondea_una_vez_sobre_la_suma(self):
        self.assertEqual(monto_objetivo("porcentaje", D("10"), [D("0.05"), D("0.05"), D("0.05")]), D("0.02"))

    def test_centavos_sueltos_a_la_mayor_base_y_entre_iguales_a_la_ultima(self):
        self.assertEqual(repartir(D("10"), [D("100"), D("100"), D("100")]), [D("3.33"), D("3.33"), D("3.34")])
        self.assertEqual(repartir(D("1"), [D("30"), D("50"), D("20")]), [D("0.30"), D("0.50"), D("0.20")])
        self.assertEqual(repartir(D("0.10"), [D("1"), D("2"), D("0")]), [D("0.03"), D("0.07"), D("0")])

    def test_nunca_pasa_de_la_base_de_una_partida(self):
        partes = repartir(D("2.99"), [D("1"), D("1"), D("1")])
        self.assertEqual(partes, [D("0.99"), D("1.00"), D("1.00")])
        self.assertEqual(repartir(D("3"), [D("1"), D("1"), D("1")]), [D("1"), D("1"), D("1")])

    def test_monto_mayor_que_el_subtotal(self):
        with self.assertRaises(ValidationError) as error:
            monto_objetivo("monto", D("100.01"), [D("100")])
        self.assertIn("descuento_documento", error.exception.message_dict)


class VentaConAjustesDeDocumento(Base):
    def test_porcentaje_sobre_el_descuento_propio(self):
        v = self.venta(
            [partida(self.tornillo, "3"), partida(self.libro, "1", descuento_porcentaje=D("10"))],
            descuento_documento=D("10"),
        )
        # Bases 300 y 45: el 10 % es 34.50, repartido 30.00 y 4.50; el libro suma sus 5.00 propios.
        self.assertEqual(descuentos(v), [D("30.00"), D("9.50")])
        self.assertEqual(montos(v), (D("350.00"), D("39.50"), D("43.20"), D("353.70")))

    def test_monto(self):
        v = self.venta(
            [partida(self.tornillo, "2"), partida(self.libro, "2")],
            descuento_documento_tipo="monto", descuento_documento=D("30"),
        )  # fmt: skip
        self.assertEqual(descuentos(v), [D("20.00"), D("10.00")])
        self.assertEqual(montos(v), (D("300.00"), D("30.00"), D("28.80"), D("298.80")))

    def test_monto_que_no_divide_exacto_cuadra_al_centavo(self):
        v = self.venta(
            [partida(self.tornillo, "1"), partida(self.tornillo, "1"), partida(self.libro, "2")],
            descuento_documento_tipo="monto", descuento_documento=D("10"),
        )  # fmt: skip
        self.assertEqual(descuentos(v), [D("3.33"), D("3.33"), D("3.34")])
        # IVA por partida: 96.67 × 0.16 = 15.47 dos veces; el libro va a tasa 0.
        self.assertEqual(montos(v), (D("300.00"), D("10.00"), D("30.94"), D("320.94")))

    def test_monto_mayor_que_el_subtotal_no_guarda(self):
        with self.assertRaises(ValidationError) as error:
            self.venta([partida(self.tornillo, "1")], descuento_documento_tipo="monto", descuento_documento=D("101"))
        self.assertIn("descuento_documento", error.exception.message_dict)

    def test_porcentaje_fuera_de_rango(self):
        with self.assertRaises(ValidationError) as error:
            self.venta([partida(self.tornillo, "1")], descuento_documento=D("101"))
        self.assertIn("descuento_documento", error.exception.message_dict)

    def test_iva_del_documento_pisa_partidas_mixtas_y_se_quita(self):
        lista = [partida(self.tornillo, "1"), partida(self.libro, "1"), partida(self.consulta_medica, "1")]
        v = self.venta(lista, fiscal_documento=IVA_16)
        self.assertEqual(montos(v), (D("180.00"), D("0.00"), D("28.80"), D("208.80")))
        self.assertEqual(list(v.partidas.values_list("traslados", flat=True)), [D("16.00"), D("8.00"), D("4.80")])
        # La copia del producto en la partida no cambia: quitar el ajuste regresa a ella.
        self.assertEqual(v.partidas.get(producto=self.libro).fiscal["iva"], "0")
        v = servicios.guardar_borrador(v, self.vendedor, {"fiscal_documento": None}, None)
        self.assertEqual(montos(v), (D("180.00"), D("0.00"), D("16.00"), D("196.00")))

    def test_fiscal_documento_invalido(self):
        with self.assertRaises(ValidationError) as error:
            self.venta([partida(self.tornillo, "1")], fiscal_documento={"objeto_impuesto": "02", "iva": "17"})
        self.assertIn("fiscal_documento", error.exception.message_dict)

    def test_nota_de_credito_sobre_venta_con_descuento_de_documento(self):
        pedido = self.pedido(
            [partida(self.tornillo, "4")], descuento_documento_tipo="monto", descuento_documento=D("10")
        )
        self.assertEqual(montos(pedido), (D("400.00"), D("10.00"), D("62.40"), D("452.40")))
        pk = pedido.partidas.get().pk
        una = notas.emitir(pedido, self.gerente, {pk: D("1")}, "Se devolvió")
        # Una de cuatro: 100 de importe, 2.50 de descuento, IVA de 97.50.
        self.assertEqual((una.subtotal, una.descuento, una.traslados, una.total),
                         (D("100.00"), D("2.50"), D("15.60"), D("113.10")))  # fmt: skip
        resto = notas.emitir(pedido, self.gerente, {pk: D("3")}, "Se devolvió el resto")
        self.assertEqual(una.total + resto.total, pedido.total)
        self.assertEqual(una.descuento + resto.descuento, D("10.00"))

    def test_duplicar_conserva_los_ajustes(self):
        v = self.venta([partida(self.tornillo, "1")], descuento_documento=D("5"), fiscal_documento=IVA_16)
        copia = servicios.duplicar(v, self.vendedor)
        self.assertEqual(
            (copia.descuento_documento, copia.fiscal_documento["iva"], copia.total), (D("5.00"), "16", v.total)
        )

    def test_accion_editar_y_detalle(self):
        v = self.venta([partida(self.tornillo, "2")])
        datos = {"id": v.pk, "descuento_documento_tipo": "monto", "descuento_documento": "20"}
        hecho = acciones.ejecutar("ventas.editar", self.vendedor, datos, via="mcp")
        self.assertEqual(montos(hecho.valor), (D("200.00"), D("20.00"), D("28.80"), D("208.80")))
        salida = acciones.ejecutar("ventas.detalle", self.vendedor, {"id": v.pk}, via="mcp").salida
        self.assertEqual((salida["descuento_documento_tipo"], salida["descuento"]), ("monto", "20.00"))
        hecho = acciones.ejecutar("ventas.editar", self.vendedor, {"id": v.pk, "descuento_documento": None}, via="mcp")
        self.assertEqual(hecho.valor.descuento, D("0.00"))
