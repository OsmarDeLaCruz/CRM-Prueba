"""djangom.contexto.reloj y su uso en automatizaciones.

T3-11, bitácora de fina 2026-11-01: seis pruebas de avisos fallaban antes de las 9:00 porque usaban la hora real.
Parchear `django.utils.timezone.now` también mueve los `default=timezone.now` de todos los modelos; el reloj
inyectable fija solo la hora con que decide la lógica de plazos.
"""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from django.test import SimpleTestCase, override_settings
from django.utils import timezone

from djangom import contexto
from djangom.automatizaciones import motor
from djangom.automatizaciones.models import Estado
from tests.app_prueba.models import Ficha
from tests.test_automatizaciones import Motor

MX = ZoneInfo("America/Mexico_City")


class RelojTests(SimpleTestCase):
    def test_fija_ahora_y_hoy_y_se_restaura(self):
        momento = datetime(2026, 11, 1, 5, 30, tzinfo=MX)
        with override_settings(TIME_ZONE="America/Mexico_City"), contexto.reloj(momento):
            self.assertEqual(contexto.ahora(), momento)
            self.assertEqual(contexto.hoy().isoformat(), "2026-11-01")
            with contexto.reloj(momento + timedelta(days=1)):
                self.assertEqual(contexto.hoy().isoformat(), "2026-11-02")
            self.assertEqual(contexto.ahora(), momento)
        self.assertAlmostEqual(contexto.ahora(), timezone.now(), delta=timedelta(seconds=5))

    def test_sin_reloj_es_la_hora_real_y_una_excepcion_lo_restaura(self):
        """Auditoría 2b sobre T3-11: el reloj es global de proceso; sin fijarlo debe ser timezone.now/localdate y una
        prueba que truena dentro del bloque no puede dejarlo fijo para las siguientes."""
        from unittest import mock

        real = datetime(2030, 1, 2, 3, 4, tzinfo=MX)
        with mock.patch("django.utils.timezone.now", return_value=real):
            self.assertEqual(contexto.ahora(), real)
            self.assertEqual(contexto.hoy(), timezone.localdate(real))
        with self.assertRaises(RuntimeError), contexto.reloj(datetime(2026, 11, 1, tzinfo=MX)):
            with contexto.reloj(datetime(2026, 11, 2, tzinfo=MX)):
                raise RuntimeError("falla dentro del bloque")
        self.assertIsNone(contexto._reloj_fijo)
        self.assertAlmostEqual(contexto.ahora(), timezone.now(), delta=timedelta(seconds=5))

    def test_sin_zona_es_error(self):
        with self.assertRaises(ValueError), contexto.reloj(datetime(2026, 11, 1, 5)):
            pass


class EsperaConRelojTests(Motor):
    def test_la_espera_cuenta_desde_el_reloj_y_retoma_con_el(self):
        momento = datetime(2026, 11, 1, 8, 0, tzinfo=MX)  # antes de las 9: la hora que tumbaba las pruebas de fina
        regla = self.regla([{"tipo": "esperar", "duracion": {"horas": 2}}, self.paso_crear("Tras la espera")])
        with contexto.reloj(momento):
            ejecucion = motor.correr(motor.crear_disparo_de(regla, "prueba", {}))
        self.assertEqual((ejecucion.estado, ejecucion.reanudar_en), (Estado.ESPERANDO, momento + timedelta(hours=2)))
        with contexto.reloj(momento + timedelta(hours=1, minutes=59)):
            motor.procesar_eventos()
        ejecucion.refresh_from_db()
        self.assertEqual(ejecucion.estado, Estado.ESPERANDO)
        with contexto.reloj(momento + timedelta(hours=2, minutes=1)):
            motor.procesar_eventos()
        ejecucion.refresh_from_db()
        self.assertEqual(ejecucion.estado, Estado.HECHA)
        self.assertTrue(Ficha.objects.filter(titulo="Tras la espera").exists())
