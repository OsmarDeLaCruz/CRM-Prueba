"""Pagar comisiones es dinero real: una fila de djangom.pagos por el neto, en la caja, reversible y sin pagarse dos veces.

Regresión del hueco: `marcar_pagadas` guardaba solo una referencia y ese dinero no aparecía en caja.
"""

from datetime import date
from unittest import skipUnless

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import transaction
from django.test import TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from djangom import acciones, contexto, permisos
from djangom.comisiones import servicios
from djangom.comisiones.models import Comision, PeriodoComision
from djangom.organizacion.models import Membresia, Organizacion
from djangom.pagos import saldos
from djangom.pagos import servicios as pagos
from djangom.pagos.models import Pago, Tipo
from tests import test_inventario_hilos
from tests.comisiones_base import ENERO, FEBRERO, Base, D
from tests.test_folios import _admite_hilos


def caja_de_hoy():
    hoy = timezone.localdate()
    return saldos.filas_de_caja(hoy, hoy)


# Las filas por pagar (persona, monto) → la fila de pagos de cada persona.
CASOS_DORADOS = [
    ("Una fila", [("ana", "100.00")], {"ana": "100.00"}),
    ("Dos filas de una persona", [("ana", "100.00"), ("ana", "0.10")], {"ana": "100.10"}),
    ("Dos personas", [("ana", "100.00"), ("beto", "33.33")], {"ana": "100.00", "beto": "33.33"}),
    ("Neto con una resta", [("ana", "100.00"), ("ana", "-30.50")], {"ana": "69.50"}),
    ("Neto en cero no mueve dinero", [("ana", "100.00"), ("ana", "-100.00")], {}),
]


class CasosDoradosTests(Base):
    def test_el_neto_de_cada_persona(self):
        for nombre, filas, esperado in CASOS_DORADOS:
            with self.subTest(nombre), transaction.atomic():
                ids = [servicios.ajustar(getattr(self, p), ENERO, D(m), "Prueba", self.jefa).pk for p, m in filas]
                self.cerrar()
                hecho = servicios.marcar_pagadas(ids, "SPEI 1", self.jefa, fecha=date(2025, 2, 5))
                self.assertEqual(hecho["marcadas"], len(ids))
                self.assertEqual({p.persona.username: str(p.monto) for p in Pago.objects.all()}, esperado)
                self.assertEqual(hecho["total"], sum((D(m) for m in esperado.values()), D("0")))
                self.assertEqual(len(hecho["recibos"]), len(esperado))
                self.assertTrue(all(c.pagada for c in Comision.objects.filter(pk__in=ids)))
                transaction.set_rollback(True)


class PagoEnCajaTests(Base):
    def cerrada(self, clave="a", persona=None):
        self.regla()
        self.base(clave, persona=persona)
        self.calcular()
        self.cerrar()
        return Comision.objects.get(clave=clave)

    def pagar(self, *ids, referencia="SPEI 1", **kw):
        return servicios.marcar_pagadas(list(ids), referencia, self.jefa, **kw)

    def test_la_comision_aparece_en_caja(self):
        c = self.cerrada()
        self.pagar(c.pk, forma_pago="03")
        c.refresh_from_db()
        p = caja_de_hoy().get()
        self.assertEqual(c.pago, p)
        self.assertEqual((p.persona, p.contacto, p.tipo, p.monto, p.referencia, p.forma_pago),
                         (self.ana, None, Tipo.DIRECTO, D("100.00"), "SPEI 1", "03"))  # fmt: skip
        self.assertEqual(saldos.corte_de_caja(caja_de_hoy())[0].salidas, D("100.00"))

    def test_una_fila_por_persona_y_cada_una_ligada(self):
        self.regla()
        self.base("a")
        self.base("b", monto="500")
        self.base("c", persona=self.beto)
        self.calcular()
        self.cerrar()
        hecho = self.pagar(*Comision.objects.values_list("pk", flat=True))
        self.assertEqual((hecho["marcadas"], hecho["total"], len(hecho["recibos"])), (3, D("250.00"), 2))
        self.assertEqual(Comision.objects.get(clave="a").pago, Comision.objects.get(clave="b").pago)
        self.assertNotEqual(Comision.objects.get(clave="a").pago, Comision.objects.get(clave="c").pago)
        self.assertEqual(Comision.objects.get(clave="a").pago.monto, D("150.00"))

    def test_lo_de_un_mes_abierto_no_deja_fila(self):
        self.regla()
        self.base()
        self.calcular()
        with self.assertRaises(ValidationError):
            self.pagar(Comision.objects.get().pk)
        self.assertFalse(Pago.objects.exists())

    def test_neto_negativo_no_deja_fila(self):
        a = servicios.ajustar(self.ana, ENERO, D("-5"), "Resta", self.jefa)
        self.cerrar()
        with self.assertRaises(ValidationError):
            self.pagar(a.pk)
        self.assertFalse(Pago.objects.exists())

    def test_referencia_que_no_cabe_en_pagos_se_rechaza_entera(self):
        c = self.cerrada()
        with self.assertRaises(ValidationError):
            self.pagar(c.pk, referencia="x" * 101)
        self.assertFalse(Pago.objects.exists())

    def test_doble_pago(self):
        c = self.cerrada()
        self.pagar(c.pk)
        self.assertEqual(self.pagar(c.pk)["marcadas"], 0)  # el reenvío no paga otra vez
        with self.assertRaises(ValidationError):
            self.pagar(c.pk, referencia="SPEI 2")
        self.assertEqual(Pago.objects.count(), 1)


class ReversoTests(Base):
    def pagadas(self):
        self.regla()
        self.base("a")
        self.base("b", monto="500")
        self.calcular()
        self.cerrar()
        servicios.marcar_pagadas(list(Comision.objects.values_list("pk", flat=True)), "SPEI 1", self.jefa)
        return Comision.objects.get(clave="a")

    def assertSinPagar(self):
        for c in Comision.objects.all():
            self.assertEqual((c.pagada_el, c.pagada_por, c.referencia_pago, c.pago), (None, None, "", None))
        self.assertEqual(saldos.corte_de_caja(caja_de_hoy())[0].salidas, D("0.00"))

    def test_revertir_desde_pagos_deja_sin_pagar_todas_sus_filas(self):
        pagos.revertir(self.pagadas().pago, "Rebotó", self.jefa)
        self.assertSinPagar()

    def test_revertir_desde_comisiones(self):
        hecho = servicios.revertir_pago(self.pagadas(), "Rebotó", self.jefa)
        self.assertEqual(hecho["revertidas"], 2)
        self.assertSinPagar()

    def test_se_puede_pagar_otra_vez(self):
        c = self.pagadas()
        primero = c.pago
        pagos.revertir(primero, "Rebotó", self.jefa)
        hecho = servicios.marcar_pagadas(list(Comision.objects.values_list("pk", flat=True)), "SPEI 2", self.jefa)
        self.assertEqual(hecho["total"], D("150.00"))
        self.assertEqual(saldos.corte_de_caja(caja_de_hoy())[0].salidas, D("150.00"))
        self.assertNotEqual(Comision.objects.get(clave="a").pago, primero)

    def test_con_fila_en_pagos_no_se_desmarca(self):
        c = self.pagadas()
        with self.assertRaises(ValidationError):
            servicios.desmarcar_pagadas([c.pk], "Se marcó mal", self.jefa)
        c.refresh_from_db()
        self.assertTrue(c.pagada)

    def test_si_su_reversa_salio_en_otro_pago_se_revierte_primero_ese(self):
        c = self.pagadas()
        primero = c.pago
        self.doble.bases = [b for b in self.doble.bases if b.clave == "b"]
        self.doble.revertidas = {"a": date(2025, 2, 3)}
        self.base("nueva", fecha=date(2025, 2, 10), monto="3000")
        self.calcular(FEBRERO)
        self.cerrar(FEBRERO)
        ids = list(Comision.objects.filter(periodo=FEBRERO).values_list("pk", flat=True))
        servicios.marcar_pagadas(ids, "SPEI 2", self.jefa)
        segundo = Comision.objects.get(clave="nueva").pago
        with self.assertRaises(ValidationError):
            pagos.revertir(primero, "Rebotó", self.jefa)
        self.assertFalse(Pago.objects.get(pk=primero.pk).revertido)
        pagos.revertir(segundo, "Rebotó", self.jefa)
        pagos.revertir(primero, "Rebotó", self.jefa)
        self.assertSinPagar()


class HistoricoTests(Base):
    """Marcada de antes de la liga: referencia sin fila. No se inventa el dinero."""

    def historica(self):
        self.regla()
        self.base()
        self.calcular()
        self.cerrar()
        Comision.objects.update(pagada_el=date(2025, 2, 5), referencia_pago="Nómina vieja", pagada_por=self.jefa)
        return Comision.objects.get()

    def test_no_aparece_en_caja_ni_se_paga_otra_vez(self):
        c = self.historica()
        self.assertFalse(caja_de_hoy().exists())
        self.assertEqual(servicios.marcar_pagadas([c.pk], "Nómina vieja", self.jefa)["marcadas"], 0)
        with self.assertRaises(ValidationError):
            servicios.marcar_pagadas([c.pk], "SPEI nuevo", self.jefa)
        self.assertFalse(Pago.objects.exists())

    def test_se_corrige_desmarcando_y_no_revirtiendo(self):
        c = self.historica()
        with self.assertRaises(ValidationError):
            servicios.revertir_pago(c, "No hay fila", self.jefa)
        self.assertEqual(servicios.desmarcar_pagadas([c.pk], "Mal", self.jefa), {"desmarcadas": 1})


class PermisosYPantallasTests(Base):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        permisos.registrar_rol("solo_comisiones", "Solo comisiones", {"comisiones": "administrar"})

    def lista(self):
        self.regla()
        self.base()
        self.calcular()
        self.cerrar()
        return Comision.objects.get()

    def test_pagar_pide_ademas_la_caja(self):
        sin_caja = self.usuario("sin_caja", "solo_comisiones")
        c = self.lista()
        with self.assertRaises(acciones.SinPermiso):
            self.correr("comisiones.marcar_pagadas", sin_caja, {"ids": [c.pk], "referencia": "P"})
        self.assertFalse(Pago.objects.exists())
        self.client.force_login(sin_caja)
        self.assertNotContains(self.client.get(reverse("djangom_comisiones:lista"), {"periodo": "mes", "mes": "2025-01"}), "Marcar pagadas")
        self.correr("comisiones.marcar_pagadas", self.jefa, {"ids": [c.pk], "referencia": "P"})
        with self.assertRaises(acciones.SinPermiso):
            self.correr("comisiones.revertir_pago", sin_caja, {"id": c.pk, "motivo": "x"})

    def test_el_detalle_ofrece_revertir_y_no_desmarcar(self):
        c = self.lista()
        servicios.marcar_pagadas([c.pk], "SPEI 1", self.jefa)
        self.client.force_login(self.jefa)
        r = self.client.get(c.get_absolute_url())
        self.assertContains(r, "Revertir el pago")
        self.assertNotContains(r, "Quitar la marca de pago")
        self.assertContains(r, Comision.objects.get().pago.folio)


class DosOrganizacionesTests(Base):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.norte = Organizacion.objects.create(nombre="Norte", prefijo_folios="NOR")
        cls.sur = Organizacion.objects.create(nombre="Sur", prefijo_folios="SUR")
        for org in (cls.norte, cls.sur):
            Membresia.objects.create(usuario=cls.jefa, organizacion=org)
            Membresia.objects.create(usuario=cls.ana, organizacion=org)

    def ajuste_en(self, org, monto):
        with contexto.usar(organizacion=org.pk):
            fila = servicios.ajustar(self.ana, ENERO, D(monto), "Prueba", self.jefa)
            self.cerrar()
        return fila

    def test_un_pago_por_organizacion(self):
        a, b = self.ajuste_en(self.norte, "10"), self.ajuste_en(self.sur, "20")
        hecho = servicios.marcar_pagadas([a.pk, b.pk], "SPEI 1", self.jefa)
        self.assertEqual(len(hecho["recibos"]), 2)
        a.refresh_from_db()
        b.refresh_from_db()
        self.assertEqual((a.pago.organizacion, b.pago.organizacion), (self.norte, self.sur))
        with contexto.usar(organizacion=self.norte.pk):
            self.assertEqual(caja_de_hoy().get(), a.pago)

    def test_el_neto_no_se_compensa_entre_organizaciones(self):
        a, b = self.ajuste_en(self.norte, "10"), self.ajuste_en(self.sur, "-5")
        with self.assertRaises(ValidationError):
            servicios.marcar_pagadas([a.pk, b.pk], "SPEI 1", self.jefa)
        self.assertFalse(Pago.objects.exists())


@skipUnless(_admite_hilos("hilos"), "La base «hilos» tiene que ser Postgres o SQLite en archivo para correr hilos.")
@override_settings(DATABASE_ROUTERS=["tests.test_inventario_hilos.TodoAHilos"], DJANGOM={})
class ConcurrenciaTest(TransactionTestCase):
    databases = {"hilos"}
    a_la_vez = test_inventario_hilos.ConcurrenciaTest.a_la_vez

    def setUp(self):
        User = get_user_model()
        self.ana = User.objects.create_user("ana", password="x")
        self.jefa = User.objects.create_superuser("jefa", password="x")
        PeriodoComision.objects.create(mes=ENERO, estado="cerrado")
        self.fila = Comision.objects.create(
            tipo="ajuste", periodo=ENERO, fecha=ENERO, comisionista=self.ana, monto=D("100"), motivo="Prueba"
        )

    def test_dos_pagos_a_la_vez_pagan_una_sola_vez(self):
        def pagar():
            return servicios.marcar_pagadas([self.fila.pk], "SPEI 1", self.jefa)

        resultados, errores = self.a_la_vez([pagar, pagar])
        self.assertEqual(errores, [])
        self.assertEqual(sorted(r["marcadas"] for r in resultados), [0, 1])
        self.assertEqual(Pago.objects.count(), 1)

    def test_con_otra_referencia_el_segundo_se_rechaza(self):
        def pagar(referencia):
            return lambda: servicios.marcar_pagadas([self.fila.pk], referencia, self.jefa)

        resultados, errores = self.a_la_vez([pagar("SPEI 1"), pagar("SPEI 2")])
        self.assertEqual((len(resultados), len(errores)), (1, 1), errores)
        self.assertIsInstance(errores[0], ValidationError)
        self.assertEqual(Pago.objects.count(), 1)
