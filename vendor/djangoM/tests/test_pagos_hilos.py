"""djangom.pagos con hilos de verdad: cobros simultáneos sobre el mismo saldo no lo sobrepasan, la misma aplicación de
un anticipo no se hace dos veces y el doble clic (mismo grupo) cobra una sola vez.

Corre sobre el alias «hilos» de tests/settings.py (SQLite en archivo con IMMEDIATE; en Postgres serializa el
select_for_update del contacto y del documento), con el mismo router que tests/test_inventario_hilos.py.
"""

import uuid
from decimal import Decimal
from unittest import skipUnless

from django.core.exceptions import ValidationError
from django.db.models import Sum
from django.test import TransactionTestCase, override_settings
from django.utils import timezone

from djangom.contactos.models import Contacto
from djangom.pagos import servicios as pagos
from djangom.pagos.models import Pago
from djangom.ventas.models import Estado, Venta
from tests import test_inventario_hilos
from tests.test_folios import _admite_hilos

D = Decimal


@skipUnless(_admite_hilos("hilos"), "La base «hilos» tiene que ser Postgres o SQLite en archivo para correr hilos.")
@override_settings(DATABASE_ROUTERS=["tests.test_inventario_hilos.TodoAHilos"])
class ConcurrenciaTest(TransactionTestCase):
    databases = {"hilos"}
    a_la_vez = test_inventario_hilos.ConcurrenciaTest.a_la_vez

    def setUp(self):
        self.cliente = Contacto.objects.create(nombre="Cliente")
        self.pedido = Venta.objects.create(
            folio="COT-1", folio_pedido="PED-1", estado=Estado.ACEPTADA, cliente=self.cliente, total=D("1000"),
            aceptada_el=timezone.now(),
        )  # fmt: skip

    def cobrar(self, monto, grupo=None):
        def tarea():
            return pagos.registrar_cobro(self.cliente, monto, documentos=[(self.pedido, monto)], grupo=grupo)

        return tarea

    def cobrado(self):
        return Pago.objects.filter(venta=self.pedido).aggregate(s=Sum("monto"))["s"] or D("0")

    def test_dos_cobros_sobre_el_mismo_saldo(self):
        resultados, errores = self.a_la_vez([self.cobrar("700"), self.cobrar("700")])
        self.assertEqual((len(resultados), len(errores)), (1, 1), errores)
        self.assertIsInstance(errores[0], ValidationError)
        self.assertEqual(self.cobrado(), D("700"))
        self.assertEqual(pagos.saldo_de(self.pedido), D("300"))

    def test_cinco_cobros_de_300_sobre_1000(self):
        resultados, errores = self.a_la_vez([self.cobrar("300") for _ in range(5)])
        self.assertEqual((len(resultados), len(errores)), (3, 2), errores)
        self.assertEqual(self.cobrado(), D("900"))
        folios = sorted(r[0].folio for r in resultados)
        self.assertEqual(folios, ["REC-00001", "REC-00002", "REC-00003"])

    def test_doble_clic_cobra_una_vez(self):
        grupo = uuid.uuid4()
        resultados, errores = self.a_la_vez([self.cobrar("400", grupo), self.cobrar("400", grupo)])
        self.assertEqual((len(resultados), errores), (2, []))
        self.assertEqual(resultados[0][0].pk, resultados[1][0].pk)
        self.assertEqual(self.cobrado(), D("400"))

    def test_el_mismo_anticipo_no_se_aplica_dos_veces(self):
        anticipo = pagos.registrar_cobro(self.cliente, "500", documentos=[], anticipo=True)[0]

        def aplicar():
            return pagos.aplicar_anticipo(anticipo, self.pedido, "400")

        resultados, errores = self.a_la_vez([aplicar, aplicar])
        self.assertEqual((len(resultados), len(errores)), (1, 1), errores)
        self.assertEqual(pagos.disponible_de(anticipo), D("100"))
        self.assertEqual(pagos.saldo_de(self.pedido), D("600"))

    def test_revertir_dos_veces_a_la_vez(self):
        pago = pagos.registrar_cobro(self.cliente, "500", documentos=[(self.pedido, "500")])[0]

        def revertir():
            return pagos.revertir(pago, "Duplicado")

        resultados, errores = self.a_la_vez([revertir, revertir])
        self.assertEqual((len(resultados), len(errores)), (1, 1), errores)
        self.assertEqual(self.cobrado(), D("0"))

    def test_dos_devoluciones_del_saldo_a_favor(self):
        """Consejo 2026-10-16, bloqueo 3: los anticipos se leen con el contacto bloqueado; no se devuelve de más."""
        pagos.registrar_cobro(self.cliente, "500", documentos=[], anticipo=True)

        def devolver():
            return pagos.registrar_devolucion(self.cliente, "400")

        resultados, errores = self.a_la_vez([devolver, devolver])
        self.assertEqual((len(resultados), len(errores)), (1, 1), errores)
        self.assertIsInstance(errores[0], ValidationError)
        self.assertEqual(pagos.saldo_de_contacto(self.cliente).a_favor, D("100"))

    def test_dos_devoluciones_de_un_pedido_pagado_de_mas(self):
        """Consejo 2026-10-16, bloqueo 4: el saldo del documento se lee con el contacto y el documento bloqueados."""
        pagos.registrar_cobro(self.cliente, "700", documentos=[(self.pedido, "700")])
        Venta.objects.filter(pk=self.pedido.pk).update(estado=Estado.CANCELADA, cancelada_el=timezone.now())

        def devolver():
            return pagos.registrar_devolucion(self.cliente, "500", documento=Venta.objects.get(pk=self.pedido.pk))

        resultados, errores = self.a_la_vez([devolver, devolver])
        self.assertEqual((len(resultados), len(errores)), (1, 1), errores)
        self.assertIsInstance(errores[0], ValidationError)
        self.assertEqual(pagos.saldo_de(Venta.objects.get(pk=self.pedido.pk)), D("-200"))
