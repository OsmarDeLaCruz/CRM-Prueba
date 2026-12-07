"""djangom.comisiones: hallazgos de revisión del 2026-11-04. Recalcular un mes reabierto no toca filas de meses posteriores,
el monto sale de la base redondeada que se guarda y marcar pagadas forma fila con cerrar y reabrir."""

import threading
from datetime import date
from unittest import mock, skipUnless

from django.contrib.auth import get_user_model
from django.db import connections, transaction
from django.db.models.query import QuerySet
from django.test import TransactionTestCase, override_settings

from djangom.comisiones import calculo, fuentes, servicios
from djangom.comisiones.models import Comision, PeriodoComision, TipoComision
from tests.comisiones_base import Base, D, Doble

MAYO = date(2025, 5, 1)
JUNIO = date(2025, 6, 1)


class MesReabiertoTests(Base):
    def setUp(self):
        super().setUp()
        self.regla()

    def test_recalcular_mayo_no_revierte_una_fila_de_junio(self):
        self.base("a", date(2025, 5, 10), "100")
        junio = self.base("b", date(2025, 6, 10), "200")
        servicios.calcular(MAYO, self.jefa)
        servicios.calcular(JUNIO, self.jefa)
        servicios.cerrar_periodo(MAYO, self.jefa)
        servicios.cerrar_periodo(JUNIO, self.jefa)
        servicios.reabrir_periodo(MAYO, "Faltó una venta", self.jefa)
        # La fuente corrigió la fecha de `b`: ahora cae en mayo, con junio ya calculado y cerrado.
        self.doble.bases.remove(junio)
        self.base("b", date(2025, 5, 20), "200")
        fila_junio = Comision.objects.get(clave="b", periodo=JUNIO)

        hecho = servicios.calcular(MAYO, self.jefa)

        self.assertEqual((hecho["creadas"], hecho["reversas"], hecho["en_mes_posterior"]), (0, 0, 1))
        self.assertFalse(Comision.objects.filter(revierte=fila_junio).exists())
        self.assertFalse(Comision.objects.filter(clave="b", periodo=MAYO).exists())
        self.assertEqual(self.neto(clave="b"), D("20.00"))

    def test_si_junio_sigue_abierto_la_base_pasa_a_mayo_sin_contarse_dos_veces(self):
        junio = self.base("b", date(2025, 6, 10), "200")
        servicios.calcular(JUNIO, self.jefa)
        self.doble.bases.remove(junio)
        self.base("b", date(2025, 5, 20), "200")
        servicios.calcular(MAYO, self.jefa)
        self.assertEqual(self.neto(clave="b"), D("20.00"))
        servicios.calcular(JUNIO, self.jefa)
        self.assertEqual(self.neto(clave="b", periodo=JUNIO), D("0.00"))
        servicios.calcular(MAYO, self.jefa)
        self.assertEqual(self.neto(clave="b", periodo=MAYO), D("20.00"))
        self.assertEqual(self.neto(clave="b"), D("20.00"))
        otra = servicios.calcular(MAYO, self.jefa)
        self.assertEqual((otra["creadas"], otra["reversas"]), (0, 0))

    def test_una_base_de_un_mes_anterior_revertida_se_sigue_corrigiendo(self):
        mayo = self.base("a", date(2025, 5, 10), "100")
        servicios.calcular(MAYO, self.jefa)
        self.doble.bases.remove(mayo)
        self.doble.revertidas["a"] = date(2025, 6, 2)
        servicios.calcular(JUNIO, self.jefa)
        reversa = Comision.objects.get(tipo=TipoComision.REVERSA, clave="a")
        self.assertEqual((reversa.periodo, reversa.monto), (JUNIO, D("-10.00")))


class BaseRedondeadaTests(Base):
    """Casos dorados: base y porcentaje que el redondeo de la base cambia."""

    def test_el_monto_sale_de_la_base_guardada(self):
        casos = [
            ("1.005", "50", "1.01", "0.51"),  # sin redondear la base serían 0.50
            ("-1.005", "50", "-1.01", "-0.51"),  # y una devolución da justo lo contrario
            ("0.045", "50", "0.05", "0.03"),  # sin redondear serían 0.02
            ("1000", "12.5", "1000.00", "125.00"),
            ("1234.56", "3.5", "1234.56", "43.21"),
        ]
        for i, (monto, porcentaje, base, esperado) in enumerate(casos):
            with self.subTest(monto=monto):
                regla = self.regla(porcentaje, nombre=f"R{i}", categoria=f"c{i}")
                b = fuentes.Base(f"k{i}", date(2025, 1, 15), D(monto), self.ana.pk, categoria=f"c{i}")
                valores = servicios._valores(b, regla, date(2025, 1, 1))
                self.assertEqual((valores["base"], valores["monto"]), (D(base), D(esperado)))
                self.assertEqual(calculo.monto_de(valores["base"], "porcentaje", porcentaje=D(porcentaje)), D(esperado))

    def test_el_monto_fijo_mira_la_base_redondeada(self):
        regla = self.regla_fija("250")
        b = fuentes.Base("k", date(2025, 1, 15), D("0.004"), self.ana.pk)
        self.assertEqual(servicios._valores(b, regla, date(2025, 1, 1))["monto"], D("0.00"))


class CandadoDelMesTests(Base):
    def test_marcar_pagadas_bloquea_el_mes_antes_que_las_comisiones(self):
        self.regla()
        self.base()
        self.calcular()
        self.cerrar()
        original, modelos = QuerySet.select_for_update, []

        def espia(qs, *args, **kwargs):
            modelos.append(qs.model)
            return original(qs, *args, **kwargs)

        with mock.patch.object(QuerySet, "select_for_update", espia):
            hecho = servicios.marcar_pagadas([Comision.objects.get().pk], "Nómina 1", self.jefa)
        self.assertEqual(hecho["marcadas"], 1)
        self.assertEqual(modelos[:2], [PeriodoComision, Comision])


@skipUnless(connections["default"].vendor == "postgresql", "Sin candados de fila en SQLite: corre en Postgres.")
@override_settings(DJANGOM={})
class CarreraTests(TransactionTestCase):
    def test_marcar_pagadas_espera_a_quien_reabre_y_ve_el_mes_abierto(self):
        usuario = get_user_model().objects.create_superuser("jefa", password="x")
        doble = Doble()
        doble.bases.append(fuentes.Base("a", date(2025, 1, 15), D("1000"), usuario.pk))
        fuentes._FUENTES["prueba"] = fuentes.Fuente("prueba", "Prueba", doble.dar_bases, doble.dar_revertidas)
        self.addCleanup(fuentes._FUENTES.pop, "prueba")
        servicios.crear_regla({"nombre": "G", "porcentaje": D("10"), "vigente_desde": date(2020, 1, 1)}, usuario)
        enero = date(2025, 1, 1)
        servicios.calcular(enero, usuario)
        servicios.cerrar_periodo(enero, usuario)
        fila = Comision.objects.get()
        desenlace = []

        def marcar():
            try:
                desenlace.append(servicios.marcar_pagadas([fila.pk], "Nómina", usuario))
            except Exception as error:  # noqa: BLE001 - la prueba mira qué le pasó al hilo
                desenlace.append(error)
            finally:
                connections.close_all()

        hilo = threading.Thread(target=marcar)
        with transaction.atomic():
            servicios.reabrir_periodo(enero, "Faltó una regla", usuario)
            hilo.start()
            hilo.join(timeout=1)
            self.assertTrue(hilo.is_alive(), "marcar_pagadas no esperó al candado del mes.")
        hilo.join(timeout=10)
        self.assertIn("sigue abierto", str(desenlace[0]))
        self.assertFalse(Comision.objects.get(pk=fila.pk).pagada)

    def _original_pagada_y_su_reversa(self):
        """Una comisión pagada en enero; su reversa y otra fila por pagar en febrero, ya cerrado."""
        usuario = get_user_model().objects.create_superuser("jefa", password="x")
        doble = Doble()
        doble.bases.append(fuentes.Base("a", date(2025, 1, 15), D("1000"), usuario.pk))
        fuentes._FUENTES["prueba"] = fuentes.Fuente("prueba", "Prueba", doble.dar_bases, doble.dar_revertidas)
        self.addCleanup(fuentes._FUENTES.pop, "prueba")
        servicios.crear_regla({"nombre": "G", "porcentaje": D("10"), "vigente_desde": date(2020, 1, 1)}, usuario)
        enero, febrero = date(2025, 1, 1), date(2025, 2, 1)
        servicios.calcular(enero, usuario)
        servicios.cerrar_periodo(enero, usuario)
        original = Comision.objects.get()
        servicios.marcar_pagadas([original.pk], "Nómina", usuario)
        original.refresh_from_db()
        doble.bases[:] = [fuentes.Base("b", date(2025, 2, 10), D("3000"), usuario.pk)]
        doble.revertidas = {"a": date(2025, 2, 3)}
        servicios.calcular(febrero, usuario)
        servicios.cerrar_periodo(febrero, usuario)
        lote = list(Comision.objects.filter(periodo=febrero).order_by("revierte").values_list("pk", flat=True))
        return usuario, original, lote

    def _en_paralelo(self, primero, segundo):
        """`primero` sin confirmar; `segundo` tiene que esperarlo y ver lo que dejó. Hallazgo del consejo del 2026-11-06: cada
        uno bloqueaba solo sus filas y leía la pareja sin candado, y pasaban los dos: el pago revertido y su reversa descontada."""
        desenlace = []

        def correr():
            try:
                desenlace.append(segundo())
            except Exception as error:  # noqa: BLE001 - la prueba mira qué le pasó al hilo
                desenlace.append(error)
            finally:
                connections.close_all()

        hilo = threading.Thread(target=correr)
        with transaction.atomic():
            primero()
            hilo.start()
            hilo.join(timeout=1)
            self.assertTrue(hilo.is_alive(), "No esperó al candado de la comisión pareja.")
        hilo.join(timeout=10)
        return str(desenlace[0])

    def test_pagar_la_reversa_espera_a_quien_revierte_la_original(self):
        usuario, original, lote = self._original_pagada_y_su_reversa()
        error = self._en_paralelo(
            lambda: servicios.revertir_pago(original, "Rebotó", usuario),
            lambda: servicios.marcar_pagadas(lote, "Nómina 2", usuario),
        )
        self.assertIn("revierte una fila sin pagar", error)
        self.assertFalse(Comision.objects.filter(pk__in=lote, pagada_el__isnull=False).exists())

    def test_revertir_la_original_espera_a_quien_paga_su_reversa(self):
        usuario, original, lote = self._original_pagada_y_su_reversa()
        error = self._en_paralelo(
            lambda: servicios.marcar_pagadas(lote, "Nómina 2", usuario),
            lambda: servicios.revertir_pago(original, "Rebotó", usuario),
        )
        self.assertIn("Su reversa ya se pagó", error)
        self.assertTrue(Comision.objects.get(pk=original.pk).pagada)
