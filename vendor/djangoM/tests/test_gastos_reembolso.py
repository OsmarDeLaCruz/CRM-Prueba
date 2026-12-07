"""El reembolso de un gasto es dinero real: fila en djangom.pagos, en la caja, reversible y sin pagarse dos veces.

Regresión del hueco: `reembolsar` guardaba solo una referencia y ese dinero no aparecía en caja.
"""

from unittest import skipUnless

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db.models import ProtectedError
from django.test import TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from djangom import acciones, contexto, permisos
from djangom.acciones.models import Ejecucion
from djangom.gastos import servicios
from djangom.gastos.models import CategoriaGasto, Estado, Gasto
from djangom.organizacion.models import Membresia, Organizacion
from djangom.pagos import saldos
from djangom.pagos import servicios as pagos
from djangom.pagos.models import Pago, Tipo
from tests import test_inventario_hilos
from tests.gastos_base import AJUSTES, FECHA, RFC_EMPRESA, Base, D
from tests.test_folios import _admite_hilos


def caja_de_hoy():
    hoy = timezone.localdate()
    return saldos.filas_de_caja(hoy, hoy)


class ReembolsoEnCajaTests(Base):
    def test_el_reembolso_aparece_en_caja(self):
        g = servicios.reembolsar(self.aprobado(), self.jefa, "SPEI 1", forma_pago="03")
        p = caja_de_hoy().get()
        self.assertEqual(g.pago, p)
        self.assertEqual((p.persona, p.contacto, p.tipo, p.monto, p.moneda, p.referencia, p.forma_pago),
                         (self.ana, None, Tipo.DIRECTO, D("116.00"), "MXN", "SPEI 1", "03"))  # fmt: skip
        self.assertEqual(p.documento, g)
        self.assertEqual(p.usuario, self.jefa)
        self.assertEqual(saldos.corte_de_caja(caja_de_hoy())[0].salidas, D("116.00"))

    def test_en_otra_moneda_sale_en_su_moneda_y_tipo_de_cambio(self):
        g = servicios.reembolsar(self.aprobado(moneda="USD", tipo_cambio=D("18.50")), self.jefa, "SPEI 1")
        self.assertEqual((g.pago.moneda, g.pago.tipo_cambio, g.pago.monto), ("USD", D("18.50"), g.total))

    def test_lo_que_falla_no_deja_fila(self):
        g = self.aprobado()
        with self.assertRaises(ValidationError):
            servicios.reembolsar(g, self.jefa, "SPEI 1", forma_pago="ZZ")
        g.refresh_from_db()
        self.assertEqual((g.estado, Pago.objects.count()), (Estado.APROBADO, 0))

    def test_doble_reembolso_se_rechaza(self):
        g = servicios.reembolsar(self.aprobado(), self.jefa, "SPEI 1")
        with self.assertRaises(ValidationError):
            servicios.reembolsar(g, self.jefa, "SPEI 2")
        self.assertEqual(Pago.objects.count(), 1)

    def test_un_pago_ligado_no_se_borra(self):
        g = servicios.reembolsar(self.aprobado(), self.jefa, "SPEI 1")
        with self.assertRaises((TypeError, ProtectedError)):
            g.pago.delete()


class ReversoTests(Base):
    def reembolsado(self):
        return servicios.reembolsar(self.aprobado(), self.jefa, "SPEI 1", forma_pago="03")

    def assertVolvioAAprobado(self, g):
        g.refresh_from_db()
        self.assertEqual((g.estado, g.pago, g.reembolso_referencia, g.reembolso_fecha, g.reembolso_forma_pago, g.reembolsado_por),
                         (Estado.APROBADO, None, "", None, "", None))  # fmt: skip
        self.assertEqual(saldos.corte_de_caja(caja_de_hoy())[0].salidas, D("0.00"))

    def test_revertir_desde_pagos_regresa_a_aprobado(self):
        g = self.reembolsado()
        pagos.revertir(g.pago, "Rebotó", self.jefa)
        self.assertVolvioAAprobado(g)

    def test_revertir_el_recibo_regresa_a_aprobado(self):
        g = self.reembolsado()
        pagos.revertir_recibo(g.pago.grupo, "Rebotó", self.jefa)
        self.assertVolvioAAprobado(g)

    def test_revertir_desde_gastos(self):
        g = servicios.revertir_reembolso(self.reembolsado(), self.jefa, "Rebotó")
        self.assertVolvioAAprobado(g)
        with self.assertRaises(ValidationError):
            servicios.revertir_reembolso(g, self.jefa, "Otra vez")

    def test_se_puede_reembolsar_otra_vez_o_cancelar(self):
        g = self.reembolsado()
        primero = g.pago
        pagos.revertir(primero, "Rebotó", self.jefa)
        g = servicios.reembolsar(Gasto.objects.get(pk=g.pk), self.jefa, "SPEI 2")
        self.assertNotEqual(g.pago, primero)
        self.assertEqual(saldos.corte_de_caja(caja_de_hoy())[0].salidas, D("116.00"))
        pagos.revertir(g.pago, "Otra vez", self.jefa)
        self.assertEqual(servicios.cancelar(Gasto.objects.get(pk=g.pk), self.jefa, "Ya no").estado, Estado.CANCELADO)

    def test_si_el_reverso_falla_el_gasto_no_cambia(self):
        g = self.reembolsado()
        with self.assertRaises(ValidationError):
            pagos.revertir(g.pago, " ", self.jefa)
        g.refresh_from_db()
        self.assertEqual(g.estado, Estado.REEMBOLSADO)

    def test_un_pago_ajeno_no_toca_el_gasto(self):
        g = self.reembolsado()
        otro = pagos.registrar_pago_a_persona(self.ana, "5")[0]
        pagos.revertir(otro, "Error", self.jefa)
        g.refresh_from_db()
        self.assertEqual(g.estado, Estado.REEMBOLSADO)


class HistoricoTests(Base):
    """Un reembolsado de antes de la liga: tiene referencia y no tiene fila. No se inventa el dinero."""

    def historico(self):
        g = self.aprobado()
        Gasto.objects.filter(pk=g.pk).update(
            estado=Estado.REEMBOLSADO, reembolso_referencia="SPEI viejo", reembolso_fecha=FECHA, reembolsado_por=self.jefa
        )  # fmt: skip
        return Gasto.objects.get(pk=g.pk)

    def test_sigue_valido_y_no_aparece_en_caja(self):
        g = self.historico()
        self.assertIsNone(g.pago)
        self.assertFalse(caja_de_hoy().exists())
        self.assertFalse(Pago.objects.exists())

    def test_no_se_paga_otra_vez_ni_se_revierte(self):
        g = self.historico()
        with self.assertRaises(ValidationError):
            servicios.reembolsar(g, self.jefa, "SPEI nuevo")
        with self.assertRaises(ValidationError):
            servicios.revertir_reembolso(g, self.jefa, "No hay fila")
        self.assertFalse(Pago.objects.exists())

    def test_la_pantalla_lo_dice(self):
        self.client.force_login(self.jefa)
        r = self.client.get(reverse("djangom_gastos:detalle", args=[self.historico().pk]))
        self.assertContains(r, "histórico")
        self.assertNotContains(r, "Revertir el reembolso")


class PermisosYAccionesTests(Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        permisos.registrar_rol("solo_gastos", "Solo gastos", {"gastos": "administrar", "contactos": "ver"})

    def correr(self, nombre, usuario, datos):
        return acciones.ejecutar(nombre, usuario, datos, via="mcp")

    def test_mover_dinero_pide_ademas_la_caja(self):
        sin_caja = self.usuario("sin_caja", "solo_gastos")
        g = self.aprobado()
        with self.assertRaises(acciones.SinPermiso):
            self.correr("gastos.reembolsar", sin_caja, {"id": g.pk, "referencia": "SPEI 1"})
        self.assertFalse(Pago.objects.exists())
        self.client.force_login(sin_caja)
        self.assertNotContains(self.client.get(reverse("djangom_gastos:detalle", args=[g.pk])), "Registrar reembolso")
        hecho = self.correr("gastos.reembolsar", self.jefa, {"id": g.pk, "referencia": "SPEI 1"})
        with self.assertRaises(acciones.SinPermiso):
            self.correr("gastos.revertir_reembolso", sin_caja, {"id": hecho.valor.pk, "motivo": "x"})

    def test_revertir_por_accion_deja_evento(self):
        g = servicios.reembolsar(self.aprobado(), self.jefa, "SPEI 1")
        hecho = self.correr("gastos.revertir_reembolso", self.jefa, {"id": g.pk, "motivo": "Rebotó"})
        self.assertEqual(hecho.valor.estado, Estado.APROBADO)
        self.assertEqual(Ejecucion.objects.get(pk=hecho.ejecucion).eventos.get().nombre, "gastos.reembolso_revertido")

    def test_detalle_nombra_el_pago(self):
        g = servicios.reembolsar(self.aprobado(), self.jefa, "SPEI 1")
        hecho = self.correr("gastos.detalle", self.jefa, {"id": g.pk}).valor
        self.assertEqual(hecho["reembolso"]["pago"]["folio"], g.pago.folio)

    def test_pantalla_revertir(self):
        g = servicios.reembolsar(self.aprobado(), self.jefa, "SPEI 1")
        self.client.force_login(self.jefa)
        self.assertContains(self.client.get(reverse("djangom_gastos:detalle", args=[g.pk])), g.pago.folio)
        r = self.client.post(reverse("djangom_gastos:revertir_reembolso", args=[g.pk]), {"motivo": "Rebotó"})
        self.assertEqual(r.status_code, 302)
        g.refresh_from_db()
        self.assertEqual(g.estado, Estado.APROBADO)


class OrganizacionTests(Base):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.norte = Organizacion.objects.create(nombre="Norte", rfc=RFC_EMPRESA, prefijo_folios="NOR")
        cls.sur = Organizacion.objects.create(nombre="Sur", rfc="OTR010101AB3", prefijo_folios="SUR")
        for usuario, org in ((cls.ana, cls.norte), (cls.jefa, cls.norte), (cls.beto, cls.sur), (cls.gerente, cls.sur)):
            Membresia.objects.create(usuario=usuario, organizacion=org)

    def test_el_pago_cuenta_en_la_organizacion_del_gasto(self):
        a = servicios.reembolsar(self.aprobado(), self.jefa, "A")
        enviado = self.enviado(self.beto)
        b = servicios.reembolsar(servicios.aprobar(enviado, self.gerente), self.gerente, "B")
        self.assertEqual((a.pago.organizacion, b.pago.organizacion), (self.norte, self.sur))
        self.assertIn("NOR", a.pago.folio)
        self.assertIn("SUR", b.pago.folio)
        with contexto.usar(organizacion=self.norte.pk):
            self.assertEqual(caja_de_hoy().get(), a.pago)

    def test_el_ajeno_no_se_reembolsa_por_accion(self):
        g = self.aprobado()
        with self.assertRaises(acciones.NoEncontrado):
            acciones.ejecutar("gastos.reembolsar", self.gerente, {"id": g.pk, "referencia": "x"}, via="mcp")
        self.assertFalse(Pago.objects.exists())


@skipUnless(_admite_hilos("hilos"), "La base «hilos» tiene que ser Postgres o SQLite en archivo para correr hilos.")
@override_settings(DATABASE_ROUTERS=["tests.test_inventario_hilos.TodoAHilos"], DJANGOM=AJUSTES)
class ConcurrenciaTest(TransactionTestCase):
    databases = {"hilos"}
    a_la_vez = test_inventario_hilos.ConcurrenciaTest.a_la_vez

    def setUp(self):
        User = get_user_model()
        self.ana = User.objects.create_user("ana", password="x")
        self.jefa = User.objects.create_superuser("jefa", password="x")
        self.gasto = Gasto.objects.create(
            folio="GTO-1", hecho_por=self.ana, categoria=CategoriaGasto.objects.create(nombre="Taxis"), concepto="Taxi",
            importe=D("100"), subtotal=D("100"), descuento=D("0"), traslados=D("0"), retenciones=D("0"), total=D("100"),
            total_mxn=D("100"), estado=Estado.APROBADO,
        )  # fmt: skip

    def test_dos_reembolsos_a_la_vez_pagan_una_sola_vez(self):
        def reembolsar():
            return servicios.reembolsar(self.gasto, self.jefa, "SPEI 1")

        resultados, errores = self.a_la_vez([reembolsar, reembolsar])
        self.assertEqual((len(resultados), len(errores)), (1, 1), errores)
        self.assertIsInstance(errores[0], ValidationError)
        self.assertEqual(Pago.objects.count(), 1)
        self.gasto.refresh_from_db()
        self.assertEqual(self.gasto.pago, Pago.objects.get())
