"""djangom.actividades con volumen: la agenda no crece con las vencidas, y los recordatorios solo
revisan el permiso de quien tiene algo pendiente.

Banco de carga 2026-10-31 (50 mil actividades, 1 vCPU).
"""

from datetime import timedelta
from io import StringIO

from django.contrib.auth.models import User
from django.core.management import call_command
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from djangom.actividades import servicios
from djangom.actividades.models import Actividad
from tests.test_actividades import Base, pantallas


def consultas(funcion) -> int:
    with CaptureQueriesContext(connection) as capturadas:
        funcion()
    return len(capturadas)


class AgendaCargaTests(Base):
    def test_vencidas_con_tope_y_hoy_completas(self):
        """Banco de carga 2026-10-31 y consejo 2026-10-31: sin periodo las vencidas toman `limite` y dicen cuántas quedan
        ocultas; las de hoy salen todas (con tope, pasadas las 50 no había forma de verlas)."""
        for i in range(60):
            self.act(-1 - (i % 30), f"Vencida {i}")
            self.act(0, f"Hoy {i}")
        agenda = servicios.agenda(Actividad.objects.all(), self.hoy)
        vencidas, de_hoy = agenda.grupo("vencidas"), agenda.grupo("hoy")
        self.assertEqual((len(vencidas.actividades), vencidas.total, vencidas.ocultas), (50, 60, 10))
        self.assertEqual((len(de_hoy.actividades), de_hoy.total, de_hoy.ocultas), (60, 60, 0))

    @pantallas
    def test_con_periodo_las_vencidas_salen_todas(self):
        """Consejo 2026-10-31: elegir un periodo que cubra las vencidas las muestra todas, y el aviso sin periodo lo
        dice; con el tope también en periodo, más allá de las 50 eran inaccesibles."""
        for i in range(60):
            self.act(-1 - (i % 30), f"Vencida {i}")
        self.client.force_login(self.ana)
        resp = self.client.get(reverse("djangom_actividades:agenda"))
        self.assertEqual(len(resp.context["agenda"].grupo("vencidas").actividades), 50)
        self.assertContains(resp, "Y 10 más.")
        self.assertContains(resp, "que las cubra")
        rango = {
            "periodo": "rango",
            "desde": f"{self.hoy - timedelta(days=40):%Y-%m-%d}",
            "hasta": f"{self.hoy:%Y-%m-%d}",
        }
        resp = self.client.get(reverse("djangom_actividades:agenda"), rango)
        vencidas = resp.context["agenda"].grupo("vencidas")
        self.assertEqual((len(vencidas.actividades), vencidas.ocultas), (60, 0))
        self.assertNotContains(resp, "Y 10 más.")

    def test_las_consultas_no_crecen_con_los_datos(self):
        """Banco de carga 2026-10-31: la agenda con N y con 3N actividades por grupo hace las mismas consultas."""

        def llenar(n):
            for i in range(n):
                self.act(-1 - i, f"V{i}", objeto=self.cliente)
                self.act(0, f"H{i}", objeto=self.cliente)
                self.act(1 + i, f"P{i}", objeto=self.cliente)

        llenar(4)
        chico = consultas(lambda: servicios.agenda(Actividad.objects.all(), self.hoy, limite=3))
        llenar(8)
        self.assertEqual(consultas(lambda: servicios.agenda(Actividad.objects.all(), self.hoy, limite=3)), chico)


class RecordatoriosCargaTests(Base):
    def test_el_permiso_solo_de_quien_tiene_pendientes(self):
        """Banco de carga 2026-10-31: 20 usuarios activos sin actividades no suman consultas."""
        self.act(0, "Pendiente")
        chico = consultas(lambda: call_command("enviar_recordatorios", "--dry-run", stdout=StringIO()))
        User.objects.bulk_create(User(username=f"extra{i}", email=f"extra{i}@ejemplo.test") for i in range(20))
        grande = consultas(lambda: call_command("enviar_recordatorios", "--dry-run", stdout=StringIO()))
        self.assertEqual(grande, chico)
