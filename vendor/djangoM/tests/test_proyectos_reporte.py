"""Reporte semanal de horas al cliente (T2-19, hatch-crm `crm/reporte_horas.py`, fedda0c y 97e1cfc).

Envío idempotente por `EnvioReporte` con la regla de apartar antes de mandar (T3-06, docs/dominio.md «Escritura»).
"""

from datetime import UTC, date, datetime, timedelta
from io import StringIO
from unittest import mock

from django.core import mail
from django.core.management import call_command
from django.core.management.base import CommandError
from django.utils import timezone

from djangom.proyectos import reporte, servicios
from djangom.proyectos.models import EnvioReporte, EstadoEnvio

from .proyectos_base import Base, h

LUNES = date(2026, 10, 26)
AHORA = datetime(2026, 11, 3, 16, 0, tzinfo=UTC)  # martes 3 nov, 10:00 en Ciudad de México


class ConHoras(Base):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        servicios.editar_proyecto(
            cls.p_norte, cls.jefa, {"reporte_semanal": True, "correo_reporte": "cliente@norte.mx"}
        )
        servicios.crear_paquete(cls.p_norte, cls.jefa, horas=h(10), inicio=date(2026, 10, 1))
        alta = servicios.registrar_horas
        alta(cls.p_norte, cls.beto, fecha=LUNES, horas=h("1.50"), descripcion="Junta")
        alta(cls.p_norte, cls.beto, fecha=LUNES, horas=h("2.25"), descripcion="Diseño")
        alta(cls.p_norte, cls.carla, fecha=date(2026, 11, 1), horas=h("0.75"), descripcion="Pruebas")
        alta(cls.p_norte, cls.carla, fecha=date(2026, 10, 30), horas=h(3), descripcion="Interno", facturable=False)
        alta(cls.p_norte, cls.beto, fecha=date(2026, 10, 25), horas=h(5), descripcion="Semana anterior")
        alta(cls.p_norte, cls.beto, fecha=date(2026, 11, 2), horas=h(5), descripcion="Semana siguiente")
        anulada = alta(cls.p_norte, cls.beto, fecha=date(2026, 10, 27), horas=h(4), descripcion="Error")
        servicios.anular_horas(anulada, cls.jefa, "Se cargó doble")


class ReporteSemanal(ConHoras):
    def test_semana_en_la_zona_del_proyecto(self):
        """Domingo 21:00 en Ciudad de México ya es lunes en UTC: la semana anterior es la de la zona, no la del
        servidor."""
        domingo_noche = datetime(2026, 11, 9, 3, 0, tzinfo=UTC)
        self.assertEqual(reporte.semana_anterior(domingo_noche), date(2026, 10, 26))
        lunes_madrugada = datetime(2026, 11, 9, 6, 30, tzinfo=UTC)
        self.assertEqual(reporte.semana_anterior(lunes_madrugada), date(2026, 11, 2))
        with self.settings(DJANGOM={"PROYECTOS_ZONA": "UTC"}):
            self.assertEqual(reporte.semana_anterior(domingo_noche), date(2026, 11, 2))

    def test_solo_horas_facturables_de_la_semana(self):
        """Casos dorados: 1.50 + 2.25 + 0.75 = 4.50 h; ni no facturables, ni anuladas, ni otras semanas."""
        datos = reporte.datos_reporte(self.p_norte, LUNES)
        self.assertEqual(datos.horas, h("4.50"))
        self.assertEqual([p["horas"] for p in datos.personas], [h("3.75"), h("0.75")])
        self.assertEqual([d["horas"] for d in datos.dias], [h("3.75"), h("0.75")])
        self.assertEqual(datos.dias[0]["filas"][0]["actividades"], "Junta · Diseño")

    def test_manda_una_vez_por_semana(self):
        self.assertEqual(reporte.reporte_semanal(self.p_norte, LUNES), reporte.Resultado.ENVIADO)
        self.assertEqual(reporte.reporte_semanal(self.p_norte, LUNES), reporte.Resultado.YA_ENVIADO)
        self.assertEqual(len(mail.outbox), 1)
        correo = mail.outbox[0]
        self.assertEqual(correo.to, ["cliente@norte.mx"])
        self.assertIn("del 26 de octubre al 1 de noviembre de 2026", correo.subject)
        self.assertIn("Horas de la semana: 4.50 h", correo.body)
        self.assertNotIn("$", correo.body)
        envio = EnvioReporte.objects.get()
        self.assertEqual((envio.estado, envio.horas, envio.semana), (EstadoEnvio.ENVIADO, h("4.50"), LUNES))
        self.assertIsNotNone(envio.enviado)

    def test_la_semana_empieza_en_lunes(self):
        """Revisión 2b: con un martes, la «semana» cruzaba dos semanas y la fila única por semana no las distinguía."""
        with self.assertRaisesMessage(ValueError, "lunes"):
            reporte.reporte_semanal(self.p_norte, LUNES + timedelta(days=1))
        self.assertFalse(EnvioReporte.objects.exists())
        self.assertEqual(len(mail.outbox), 0)

    def test_envio_fallido_queda_reintentable(self):
        with mock.patch("django.core.mail.EmailMultiAlternatives.send", side_effect=OSError("SMTP caído")):
            with self.assertRaises(OSError):
                reporte.reporte_semanal(self.p_norte, LUNES)
        self.assertFalse(EnvioReporte.objects.exists())
        self.assertEqual(reporte.reporte_semanal(self.p_norte, LUNES), reporte.Resultado.ENVIADO)
        self.assertEqual(len(mail.outbox), 1)

    def test_apartado_vigente_no_duplica_y_huerfano_se_reintenta(self):
        """Otra corrida tiene la semana apartada: no se manda. Si el proceso murió (apartado viejo), se reaparta."""
        envio = EnvioReporte.objects.create(proyecto=self.p_norte, semana=LUNES, correo="cliente@norte.mx")
        self.assertEqual(reporte.reporte_semanal(self.p_norte, LUNES), reporte.Resultado.YA_ENVIADO)
        self.assertEqual(len(mail.outbox), 0)
        EnvioReporte.objects.filter(pk=envio.pk).update(apartado=timezone.now() - timedelta(minutes=31))
        self.assertEqual(reporte.reporte_semanal(self.p_norte, LUNES), reporte.Resultado.ENVIADO)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(EnvioReporte.objects.get().estado, EstadoEnvio.ENVIADO)

    def test_sin_correo_o_sin_horas_no_manda(self):
        servicios.editar_proyecto(self.p_sur, self.jefa, {"reporte_semanal": True})
        self.assertEqual(reporte.reporte_semanal(self.p_sur, LUNES), reporte.Resultado.SIN_CORREO)
        self.assertEqual(reporte.reporte_semanal(self.p_norte, date(2026, 10, 12)), reporte.Resultado.SIN_HORAS)
        self.assertFalse(EnvioReporte.objects.exists())

    def test_correo_del_contacto_si_el_proyecto_no_trae(self):
        servicios.editar_proyecto(self.p_norte, self.jefa, {"correo_reporte": ""})
        self.norte.correo = "contacto@norte.mx"
        self.norte.save()
        self.p_norte.refresh_from_db()
        self.assertEqual(reporte.reporte_semanal(self.p_norte, LUNES), reporte.Resultado.ENVIADO)
        self.assertEqual(mail.outbox[0].to, ["contacto@norte.mx"])


class ComandoDiario(ConHoras):
    def correr(self, *args):
        salida = StringIO()
        call_command("reporte_semanal", "--ahora", "2026-11-03T10:00", *args, stdout=salida, stderr=StringIO())
        return salida.getvalue()

    def test_correr_a_diario_no_duplica(self):
        self.correr()
        salida = self.correr()
        self.assertIn("ya se mandó esa semana", salida)
        self.assertEqual(len(mail.outbox), 1)

    def test_error_termina_con_error_y_la_siguiente_corrida_lo_manda(self):
        with mock.patch("django.core.mail.EmailMultiAlternatives.send", side_effect=OSError("SMTP caído")):
            with self.assertRaises(CommandError):
                self.correr()
        self.correr()
        self.assertEqual(len(mail.outbox), 1)

    def test_simulacion_no_manda_ni_marca(self):
        salida = self.correr("--dry-run")
        self.assertIn("4.50 h", salida)
        self.assertEqual(len(mail.outbox), 0)
        self.assertFalse(EnvioReporte.objects.exists())

    def test_ahora_por_defecto(self):
        with mock.patch("django.utils.timezone.now", return_value=AHORA):
            call_command("reporte_semanal", stdout=StringIO())
        self.assertEqual(EnvioReporte.objects.get().semana, LUNES)
