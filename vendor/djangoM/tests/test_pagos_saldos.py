"""djangom.pagos, lectura: casos dorados de antigüedad de saldos, estado de cuenta y saldo de contacto con fechas
controladas (pedidos aceptados y cobros en días fijos de 2026).

Escenario (Libro = $50; vencimiento = día del pedido + días de crédito):

    P1  1000  aceptado 05-ene, 30 días → vence 04-feb      cobro 400 el 01-feb
    P2   500  aceptado 10-feb, 45 días → vence 27-mar      cobro 100 el 28-abr
    P3  2000  aceptado 20-mar, contado → vence 20-mar      cobro 2000 el 25-mar (liquidado)
    P4   400  aceptado 25-abr, 30 días → vence 25-may
    P6   200  aceptado 10-abr, contado → vence 10-abr
    P7   100  aceptado 15-feb, cancelado el 10-mar
    P5   300  aceptado 01-dic-2025, contado, de otro cliente
    anticipo 100 el 26-mar, revertido el 27-mar
"""

from datetime import date

from djangom.pagos import servicios as pagos
from djangom.pagos.saldos import saldo_al, tramo_de
from djangom.periodo import periodo_mes, periodo_rango
from djangom.ventas import servicios as ventas
from djangom.ventas.models import Venta

from .pagos_base import Base, D, momento


class TramoTest(Base):
    def test_bordes(self):
        casos = [(-10, "por_vencer"), (0, "por_vencer"), (1, "1_30"), (30, "1_30"), (31, "31_60"), (60, "31_60"),
                 (61, "61_90"), (90, "61_90"), (91, "mas_90"), (400, "mas_90")]  # fmt: skip
        for dias, tramo in casos:
            with self.subTest(dias=dias):
                self.assertEqual(tramo_de(dias), tramo)


class EscenarioTest(Base):
    def setUp(self):
        self.p1 = self.pedido_de(20, date(2026, 1, 5), 30)
        self.p2 = self.pedido_de(10, date(2026, 2, 10), 45)
        self.p3 = self.pedido_de(40, date(2026, 3, 20))
        self.p4 = self.pedido_de(8, date(2026, 4, 25), 30)
        self.p6 = self.pedido_de(4, date(2026, 4, 10))
        self.p7 = self.pedido_de(2, date(2026, 2, 15))
        ventas.cancelar(self.p7, self.vendedor, "Se canceló")
        Venta.objects.filter(pk=self.p7.pk).update(cancelada_el=momento(date(2026, 3, 10)))
        self.p7.refresh_from_db()
        self.p5 = self.pedido_de(6, date(2025, 12, 1), cliente=self.otro_cliente)
        pagos.registrar_cobro(self.cliente, "400", documentos=[(self.p1, "400")], fecha=date(2026, 2, 1))
        pagos.registrar_cobro(self.cliente, "2000", documentos=[(self.p3, None)], fecha=date(2026, 3, 25))
        pagos.registrar_cobro(self.cliente, "100", documentos=[(self.p2, "100")], fecha=date(2026, 4, 28))
        anticipo = pagos.registrar_cobro(self.cliente, "100", documentos=[], anticipo=True, fecha=date(2026, 3, 26))
        pagos.revertir(anticipo[0], "Cheque sin fondos", self.tesorero, fecha=date(2026, 3, 27))

    def test_antiguedad_al_30_de_abril(self):
        a = pagos.antiguedad(date(2026, 4, 30))
        self.assertEqual(
            [(c, t) for c, _, t in a.tramos],
            [("por_vencer", D("400")), ("1_30", D("200")), ("31_60", D("400")), ("61_90", D("600")),
             ("mas_90", D("300"))],
        )  # fmt: skip
        self.assertEqual((a.total, a.vencido), (D("1900"), D("1500")))
        self.assertEqual(
            [(f.contacto, f.total) for f in a.filas], [(self.cliente, D("1600")), (self.otro_cliente, D("300"))]
        )
        self.assertEqual(a.filas[0].tramos, [D("400"), D("200"), D("400"), D("600"), D("0")])
        docs = {p.documento.pk: (p.saldo, p.vence, p.dias_vencido) for p in a.filas[0].documentos}
        self.assertEqual(docs[self.p1.pk], (D("600"), date(2026, 2, 4), 85))
        self.assertEqual(docs[self.p2.pk], (D("400"), date(2026, 3, 27), 34))
        self.assertNotIn(self.p3.pk, docs)

    def test_antiguedad_a_un_corte_pasado(self):
        # Al 31 de marzo: P4 y P6 no existían y el cobro de P2 (28-abr) todavía no.
        a = pagos.antiguedad(date(2026, 3, 31))
        self.assertEqual(a.totales, {"por_vencer": D("0"), "1_30": D("500"), "31_60": D("600"), "61_90": D("0"),
                                     "mas_90": D("300")})  # fmt: skip
        # Antes del cobro de P1 (01-feb), P1 todavía no vencía.
        self.assertEqual(pagos.antiguedad(date(2026, 1, 31), contacto=self.cliente).totales["por_vencer"], D("1000"))

    def test_estado_de_cuenta_de_marzo(self):
        e = pagos.estado_de_cuenta(self.cliente, periodo_mes(2026, 3))
        self.assertEqual(e.saldo_inicial, D("1200"))  # P1 + P2 + P7 − 400
        filas = [(m.fecha.day, m.concepto, m.cargo, m.abono, m.saldo) for m in e.movimientos]
        self.assertEqual(filas, [
            (10, f"Cancelación de Pedido {self.p7.folio_pedido}", D("0"), D("100"), D("1100")),
            (20, f"Pedido {self.p3.folio_pedido}", D("2000"), D("0"), D("3100")),
            (25, "Liquidación", D("0"), D("2000"), D("1100")),
            (26, "Anticipo", D("0"), D("100"), D("1000")),
            (27, "Reverso de REC-00004", D("100"), D("0"), D("1100")),
        ])  # fmt: skip
        self.assertEqual((e.cargos, e.abonos, e.saldo_final), (D("2100"), D("2200"), D("1100")))
        self.assertEqual(e.saldo_final, saldo_al(self.cliente, "cobro", "MXN", date(2026, 3, 31)))

    def test_estado_de_cuenta_de_abril_cuadra_con_la_antiguedad(self):
        e = pagos.estado_de_cuenta(self.cliente, periodo_mes(2026, 4))
        self.assertEqual(e.saldo_inicial, D("1100"))
        self.assertEqual([(m.fecha.day, m.cargo, m.abono) for m in e.movimientos],
                         [(10, D("200"), D("0")), (25, D("400"), D("0")), (28, D("0"), D("100"))])  # fmt: skip
        self.assertEqual(e.saldo_final, D("1600"))
        self.assertEqual(e.saldo_final, pagos.antiguedad(date(2026, 4, 30)).filas[0].total)

    def test_un_rango_largo_da_lo_mismo_que_los_meses(self):
        e = pagos.estado_de_cuenta(self.cliente, periodo_rango(date(2026, 1, 1), date(2026, 4, 30)))
        self.assertEqual((e.saldo_inicial, e.saldo_final), (D("0"), D("1600")))
        self.assertEqual((e.cargos, e.abonos), (D("4300"), D("2700")))

    def test_saldo_de_contacto(self):
        s = pagos.saldo_de_contacto(self.cliente, al=date(2026, 4, 30))
        self.assertEqual((s.por_cobrar, s.a_favor, s.vencido, s.neto), (D("1600"), D("0"), D("1200"), D("1600")))
        pagos.registrar_cobro(self.cliente, "250", documentos=[], anticipo=True)
        s = pagos.saldo_de_contacto(self.cliente)
        self.assertEqual((s.a_favor, s.neto), (D("250"), D("1350")))
        self.assertEqual(pagos.saldo_de_contacto(self.otro_cliente).por_cobrar, D("300"))

    def test_saldo_de_documento_a_una_fecha(self):
        self.assertEqual(pagos.saldo_de(self.p1, date(2026, 1, 31)), D("1000"))
        self.assertEqual(pagos.saldo_de(self.p1, date(2026, 2, 1)), D("600"))
        self.assertEqual(pagos.saldo_de(self.p1, date(2026, 1, 4)), D("0"))  # todavía no era pedido
        self.assertEqual(pagos.saldo_de(self.p7), D("0"))
        self.assertEqual(pagos.saldo_de(self.p7, date(2026, 3, 9)), D("100"))
