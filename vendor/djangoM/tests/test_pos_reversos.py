"""djangom.pos: un reverso hecho desde `pagos` sobre un cobro de mostrador. Hallazgo de revisión del 2026-11-04: quedaba
fuera de `ReciboTurno`, el corte esperaba dinero que ya no estaba y cancelar o devolver esa venta tronaba."""

from django.core.exceptions import ValidationError
from django.urls import reverse

from djangom import acciones
from djangom.pagos import servicios as pagos
from djangom.pagos.models import Pago, Tipo
from djangom.pos import consultas
from djangom.pos import servicios as pos
from djangom.pos.corte import Recibido
from djangom.pos.models import EstadoMostrador, ReciboTurno
from tests.pos_base import Base, D


class ReversoDesdePagosTests(Base):
    def setUp(self):
        self.turno = self.abrir()

    def venta(self, turno=None, cobros=None, piezas="1"):
        return self.vender(
            turno or self.turno, [pos.Linea(self.tornillo, D(piezas))], cobros or [Recibido("01", D("116"))]
        )

    def cobro(self, hecha, forma="01"):
        return Pago.objects.get(grupo__in=hecha.recibos.values("grupo"), forma_pago=forma)

    def revertir(self, hecha, forma="01"):
        return pagos.revertir(self.cobro(hecha, forma), "Desde cobranza", self.supervisor)

    def reversos(self, hecha):
        return Pago.objects.filter(venta=hecha.venta, tipo=Tipo.REVERSO)

    def test_con_turno_abierto_el_corte_refleja_el_reverso_y_cierra_sin_diferencia(self):
        hecha = self.venta()
        self.assertEqual(consultas.corte_de(self.turno).esperado, D("616"))
        self.revertir(hecha)
        linea = consultas.corte_de(self.turno).linea("01")
        self.assertEqual((linea.cobros, linea.devoluciones, linea.esperado), (D("116"), D("116"), D("500")))
        pos.cerrar_turno(self.turno, self.cajero, {"01": "500"})
        self.turno.refresh_from_db()
        corte = consultas.corte_de(self.turno)
        self.assertEqual((corte.esperado, corte.diferencia), (D("500"), D("0")))
        self.assertEqual(self.turno.arqueo.get(forma_pago="01").esperado, D("500"))
        self.assertEqual(list(consultas.ajustes_fuera_de_turno(self.turno)), [])

    def test_un_retiro_no_se_lleva_lo_que_ya_se_revirtio(self):
        self.revertir(self.venta())
        with self.assertRaisesMessage(ValidationError, "debe haber $500.00"):
            pos.registrar_movimiento(self.turno, self.cajero, "retiro", "600", "A bóveda")

    def test_cancelar_una_venta_ya_revertida_no_truena_ni_revierte_otra_vez(self):
        hecha = self.venta()
        self.revertir(hecha)
        cancelada = pos.cancelar_venta(hecha, self.supervisor, "Se arrepintió")
        self.assertEqual(cancelada.estado, EstadoMostrador.CANCELADA)
        self.assertEqual(self.reversos(hecha).count(), 1)
        self.assertEqual(self.existencia(), D("10"))
        self.assertEqual(consultas.corte_de(self.turno).esperado, D("500"))

    def test_cancelar_con_un_recibo_revertido_revierte_solo_el_otro(self):
        hecha = self.venta(cobros=[Recibido("01", D("116")), Recibido("04", D("116"))], piezas="2")
        self.revertir(hecha, "01")
        pos.cancelar_venta(hecha, self.supervisor, "Se arrepintió")
        self.assertEqual(self.reversos(hecha).count(), 2)
        self.assertEqual(consultas.cobrado_por_forma(hecha), {})
        self.assertEqual(consultas.corte_de(self.turno).esperado, D("500"))

    def test_devolver_una_venta_ya_revertida_no_truena_ni_saca_dinero_otra_vez(self):
        hecha = self.venta()
        self.revertir(hecha)
        devuelta = pos.devolver_venta(hecha, self.supervisor, "Regresó todo")
        self.assertEqual(devuelta.estado, EstadoMostrador.DEVUELTA)
        self.assertFalse(Pago.objects.filter(venta=hecha.venta, tipo=Tipo.DEVOLUCION).exists())
        self.assertEqual(self.reversos(hecha).count(), 1)
        self.assertEqual(consultas.corte_de(self.turno).esperado, D("500"))

    def test_devolver_con_un_recibo_revertido_saca_solo_lo_que_sigue_cobrado(self):
        hecha = self.venta(cobros=[Recibido("01", D("116")), Recibido("04", D("116"))], piezas="2")
        self.revertir(hecha, "01")
        pos.devolver_venta(hecha, self.supervisor, "Regresó todo")
        devoluciones = Pago.objects.filter(venta=hecha.venta, tipo=Tipo.DEVOLUCION)
        self.assertEqual([(d.forma_pago, d.monto) for d in devoluciones], [("04", D("-116"))])

    def test_las_formas_de_la_venta_salen_netas_del_reverso(self):
        hecha = self.venta(cobros=[Recibido("01", D("116")), Recibido("04", D("116"))], piezas="2")
        self.revertir(hecha, "01")
        self.assertEqual(consultas.formas_de([hecha])[hecha.pk], {"01": D("0"), "04": D("116")})
        self.assertEqual(consultas.cobrado_por_forma(hecha), {"04": D("116")})


class TurnoCerradoTests(Base):
    def setUp(self):
        self.turno = self.abrir()
        self.hecha = self.vender(self.turno, [pos.Linea(self.tornillo, D("1"))], [Recibido("01", D("116"))])
        pos.cerrar_turno(self.turno, self.cajero, {"01": "616"})
        self.turno.refresh_from_db()
        grupo = self.hecha.recibos.get().grupo
        self.reverso = pagos.revertir(Pago.objects.get(grupo=grupo), "Cheque devuelto", self.supervisor)[0]

    def test_no_cambia_su_arqueo_ni_su_corte_y_el_reverso_queda_como_ajuste(self):
        self.assertEqual(self.turno.arqueo.get(forma_pago="01").esperado, D("616"))
        corte = consultas.corte_de(self.turno)
        self.assertEqual((corte.esperado, corte.contado, corte.diferencia), (D("616"), D("616"), D("0")))
        self.assertEqual(list(consultas.ajustes_fuera_de_turno(self.turno)), [self.reverso])
        self.assertFalse(ReciboTurno.objects.filter(grupo=self.reverso.grupo).exists())

    def test_el_siguiente_turno_no_lo_absorbe_y_devolver_no_saca_dinero_otra_vez(self):
        siguiente = self.abrir()
        self.assertEqual(consultas.corte_de(siguiente).esperado, D("500"))
        devuelta = pos.devolver_venta(self.hecha, self.supervisor, "Regresó", turno=siguiente)
        self.assertEqual(devuelta.estado, EstadoMostrador.DEVUELTA)
        self.assertEqual(consultas.corte_de(siguiente).esperado, D("500"))
        self.assertFalse(Pago.objects.filter(venta=self.hecha.venta, tipo=Tipo.DEVOLUCION).exists())
        self.assertEqual(consultas.corte_de(self.turno).esperado, D("616"))

    def test_el_ajuste_se_lee_por_accion_y_en_pantalla(self):
        hecho = acciones.ejecutar("pos.turno", self.supervisor, {"id": self.turno.pk}, via="mcp")
        ajustes = hecho.salida["ajustes_fuera_de_turno"]
        self.assertEqual([(a["folio"], a["forma"], a["monto"]) for a in ajustes],
                         [(self.reverso.folio, "01", "-116.00")])  # fmt: skip
        self.client.force_login(self.supervisor)
        r = self.client.get(reverse("djangom_pos:turno", args=[self.turno.pk]))
        self.assertContains(r, "Ajustes fuera de turno")
        self.assertContains(r, self.reverso.folio)
