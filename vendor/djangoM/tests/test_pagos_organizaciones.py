"""djangom.pagos con dos organizaciones: pendientes, saldo y estado de cuenta cuadran entre sí en cada vista. Hallazgo de
revisión del 2026-11-04: lo sin organización lo ven todas, pero su pago se sellaba con la activa; con otra activa la factura
salía liquidada en `Pendientes` y debida en `saldo_al`, y un anticipo ya consumido seguía a favor."""

from datetime import date
from types import SimpleNamespace

from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

from djangom import contexto
from djangom.pagos import saldos
from djangom.pagos import servicios as pagos
from djangom.pagos.models import Pago
from djangom.ventas.models import Venta
from tests.organizacion_base import DosOrganizaciones, SinOrganizaciones, organizacion
from tests.pagos_base import D


class CuadreTests(DosOrganizaciones):
    def setUp(self):
        self.periodo = SimpleNamespace(desde=date(2020, 1, 1), hasta=timezone.localdate())

    def revisar(self, org, por_cobrar, a_favor):
        """Las cifras de la vista de `org` (None es «Todas») y el cuadre: los cuatro caminos dan el mismo neto."""
        with contexto.usar(organizacion=org.pk if org else None):
            s = saldos.saldo_de_contacto(self.cliente)
            al = saldos.saldo_al(self.cliente, "cobro", "MXN", self.periodo.hasta)
            final = saldos.estado_de_cuenta(self.cliente, self.periodo).saldo_final
            abiertos = sum((p.saldo for p in saldos.Pendientes("cobro", contacto=self.cliente) if p.saldo > 0), D("0"))
        vista = org.nombre if org else "Todas"
        self.assertEqual((s.por_cobrar, s.a_favor), (D(por_cobrar), D(a_favor)), vista)
        self.assertEqual(abiertos, D(por_cobrar), vista)
        self.assertEqual(al, D(por_cobrar) - D(a_favor), vista)
        self.assertEqual(final, D(por_cobrar) - D(a_favor), vista)

    def revisar_todas(self, por_cobrar="0", a_favor="0"):
        for org in (self.a, self.b, None):
            with self.subTest(org=org):
                self.revisar(org, por_cobrar, a_favor)

    def anticipo_en_a(self, monto="100"):
        with contexto.usar(organizacion=self.a.pk):
            return pagos.registrar_cobro(self.cliente, D(monto), anticipo=True, forma_pago="03", usuario=self._jefa())[0]

    def anticipo_sin_organizacion(self, monto="100"):
        """Lo que quedó de antes de abrir la primera organización."""
        fila = self.anticipo_en_a(monto)
        models.QuerySet(Pago).filter(pk=fila.pk).update(organizacion=None)
        return Pago.objects.get(pk=fila.pk)

    def test_documento_sin_organizacion_cobrado_por_a(self):
        factura = self.huerfano()
        self.revisar_todas(por_cobrar="100")
        with contexto.usar(organizacion=self.a.pk):
            fila = self.cobro([(factura, D("100"))])[0]
        self.assertIsNone(fila.organizacion_id)
        self.revisar_todas()

    def test_cobro_parcial_y_su_reverso_desde_otra_organizacion(self):
        factura = self.huerfano()
        with contexto.usar(organizacion=self.a.pk):
            fila = self.cobro([(factura, D("40"))], monto="40")[0]
        self.revisar_todas(por_cobrar="60")
        with contexto.usar(organizacion=self.b.pk):
            pagos.revertir(fila, "Cheque devuelto", self._jefa())
        self.revisar_todas(por_cobrar="100")

    def test_devolucion_de_un_documento_sin_organizacion(self):
        factura = self.huerfano()
        with contexto.usar(organizacion=self.a.pk):
            self.cobro([(factura, D("100"))])
        Venta.objects.filter(pk=factura.pk).update(total=D("60"))
        factura.refresh_from_db()
        self.revisar_todas(a_favor="40")
        with contexto.usar(organizacion=self.b.pk):
            fila = pagos.registrar_devolucion(self.cliente, D("40"), documento=factura, forma_pago="03",
                                              usuario=self._jefa())[0]  # fmt: skip
        self.assertIsNone(fila.organizacion_id)
        self.revisar_todas()

    def test_anticipo_sin_organizacion_aplicado_a_un_documento_de_b(self):
        anticipo = self.anticipo_sin_organizacion()
        self.revisar_todas(a_favor="100")
        factura = self.pedido_en(self.b)
        with contexto.usar(organizacion=self.b.pk):
            sale, entra = pagos.aplicar_anticipo(anticipo, factura, D("100"), self._jefa())
        self.assertEqual((sale.organizacion_id, entra.organizacion_id), (None, self.b.pk))
        self.revisar_todas()

    def test_anticipo_sin_organizacion_aplicado_en_parte_y_revertido(self):
        anticipo = self.anticipo_sin_organizacion("150")
        factura = self.pedido_en(self.b)
        with contexto.usar(organizacion=self.b.pk):
            _, entra = pagos.aplicar_anticipo(anticipo, factura, D("100"), self._jefa())
        self.revisar_todas(a_favor="50")
        with contexto.usar(organizacion=self.b.pk):
            pagos.revertir(entra, "Mal aplicado", self._jefa())
        for org, por_cobrar in ((self.a, "0"), (self.b, "100"), (None, "100")):
            with self.subTest(org=org):
                self.revisar(org, por_cobrar, "150")

    def test_anticipo_de_a_aplicado_a_un_documento_sin_organizacion(self):
        factura = self.huerfano()
        anticipo = self.anticipo_en_a()
        with contexto.usar(organizacion=self.a.pk):
            sale, entra = pagos.aplicar_anticipo(anticipo, factura, D("100"), self._jefa())
        self.assertEqual((sale.organizacion_id, entra.organizacion_id), (self.a.pk, None))
        self.revisar_todas()

    def test_lo_que_sobra_de_un_cobro_sin_organizacion_es_anticipo_de_la_activa(self):
        factura = self.huerfano()
        with contexto.usar(organizacion=self.a.pk):
            filas = self.cobro([(factura, D("100"))], monto="130", anticipo=True)
        self.assertEqual([f.organizacion_id for f in filas], [None, self.a.pk])
        self.assertEqual(filas[0].folio, filas[1].folio)
        self.revisar(self.a, "0", "30")
        self.revisar(self.b, "0", "0")
        self.revisar(None, "0", "30")

    def test_un_recibo_con_documento_de_a_y_otro_sin_organizacion(self):
        de_a, sin = self.pedido_en(self.a), self.huerfano()
        with contexto.usar(organizacion=self.a.pk):
            filas = self.cobro([(de_a, D("100")), (sin, D("100"))], monto="200")
        self.assertEqual([f.organizacion_id for f in filas], [self.a.pk, None])
        self.revisar_todas()

    def test_devolver_saldo_a_favor_de_dos_anticipos(self):
        sin = self.anticipo_sin_organizacion("50")
        de_a = self.anticipo_en_a("50")
        with contexto.usar(organizacion=self.a.pk):
            filas = pagos.registrar_devolucion(self.cliente, D("100"), forma_pago="03", usuario=self._jefa())
        self.assertEqual({f.anticipo_id: f.organizacion_id for f in filas}, {sin.pk: None, de_a.pk: self.a.pk})
        self.revisar_todas()

    def test_sin_activa_lo_que_sobra_todavia_pide_elegir(self):
        factura = self.huerfano()
        with self.assertRaisesMessage(ValidationError, "Elige"):
            pagos.registrar_cobro(self.cliente, D("130"), documentos=[(factura, D("100"))], anticipo=True,
                                  forma_pago="03", usuario=self.ambos)  # fmt: skip

    def test_un_pago_sobre_un_documento_de_b_sigue_siendo_de_b(self):
        factura = self.pedido_en(self.b)
        with contexto.usar(organizacion=self.b.pk):
            fila = self.cobro([(factura, D("100"))])[0]
        self.assertEqual(fila.organizacion_id, self.b.pk)
        self.revisar_todas()


class UnaOrganizacionTests(SinOrganizaciones):
    """Con una sola nada se filtra: el pago se sigue sellando con ella, como hasta hoy."""

    def test_el_pago_sobre_un_documento_sin_organizacion_toma_la_unica(self):
        factura = self.pedido_en(None)
        unica = organizacion("Única")
        fila = self.cobro([(factura, D("100"))])[0]
        self.assertEqual(fila.organizacion_id, unica.pk)

    def test_el_anticipo_sin_organizacion_y_su_aplicacion_toman_la_unica(self):
        anticipo = pagos.registrar_cobro(self.cliente, D("100"), anticipo=True, forma_pago="03", usuario=self._jefa())[0]
        factura = self.pedido_en(None)
        unica = organizacion("Única")
        sale, entra = pagos.aplicar_anticipo(anticipo, factura, D("100"), self._jefa())
        self.assertEqual((sale.organizacion_id, entra.organizacion_id), (None, None))
        factura_dos = self.pedido_en(unica)
        anticipo_dos = pagos.registrar_cobro(self.cliente, D("100"), anticipo=True, forma_pago="03", usuario=self._jefa())[0]
        sale, entra = pagos.aplicar_anticipo(anticipo_dos, factura_dos, D("100"), self._jefa())
        self.assertEqual((sale.organizacion_id, entra.organizacion_id), (unica.pk, unica.pk))
