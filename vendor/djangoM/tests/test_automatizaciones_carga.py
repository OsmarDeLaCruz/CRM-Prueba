"""djangom.automatizaciones con volumen: el tick del motor y el de fechas no crecen con el outbox ni con la ventana,
la purga del outbox no borra lo pendiente, el aviso por correo usa una sola conexión y el historial filtra por rango
sin cargar los JSON que solo muestra el detalle.

Banco de carga 2026-10-31 (200 mil eventos en el outbox, 90 mil ejecuciones de reglas, 1 vCPU).
"""

import smtplib
from datetime import date, datetime, timedelta
from unittest import mock
from zoneinfo import ZoneInfo

from django.contrib.auth.models import User
from django.core import mail
from django.core.management import call_command
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from djangom import acciones, permisos
from djangom.acciones.models import Evento
from djangom.automatizaciones import motor, programados
from djangom.automatizaciones.models import Avance, EjecucionDeRegla, Estado
from djangom.automatizaciones.purga import purgar_eventos
from djangom.permisos import registro as registro_permisos
from tests.app_prueba.models import Cuenta, Linea
from tests.test_automatizaciones import Motor
from tests.test_automatizaciones_b import LISTA_FECHAS

MX = ZoneInfo("America/Mexico_City")


def consultas(funcion) -> int:
    with CaptureQueriesContext(connection) as capturadas:
        funcion()
    return len(capturadas)


class TickTests(Motor):
    def eventos(self, n):
        return Evento.objects.bulk_create(
            Evento(nombre="fichas.creada", datos={"salida": {"texto": "x"}}) for _ in range(n)
        )

    def test_el_repaso_del_margen_no_crece_con_los_eventos(self):
        """Banco de carga 2026-10-31: los eventos del margen ya disparados se descartan con una consulta, sin un
        INSERT fallido (savepoint) por evento y regla."""
        self.regla(pasos=[])
        self.regla(pasos=[], evento="fichas.*")
        self.eventos(3)
        motor.procesar_eventos()
        chico = consultas(motor.procesar_eventos)
        self.eventos(9)
        motor.procesar_eventos()
        self.assertEqual(EjecucionDeRegla.objects.count(), 2 * 12)
        self.assertEqual(consultas(motor.procesar_eventos), chico)
        self.assertEqual(EjecucionDeRegla.objects.count(), 2 * 12)


@override_settings(DJANGOM=LISTA_FECHAS)
class FechaCargaTests(Motor):
    HOY = date(2026, 11, 10)

    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(registro_permisos.restaurar, registro_permisos.copia())
        permisos.registrar_alcance(Cuenta, lambda usuario, qs: qs.filter(linea__miembros=usuario))
        super().setUpClass()

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.propia = Linea.objects.create(nombre="Propia")
        cls.propia.miembros.add(cls.robot)
        # La arma una persona administradora: jefa no ve las cuentas que ve el robot (alcance por fila).
        cls.admin = User.objects.create_superuser("admin_fecha", "admin@example.com", "x")

    def regla_de_fecha(self, campo="vence", dias=-3):
        datos = {
            "nombre": "Vence", "cuenta_id": self.robot.pk, "activa": True,
            "disparador": {"tipo": "fecha", "modelo": "app_prueba.cuenta", "campo": campo, "dias": dias},
            "pasos": [self.paso_crear("Vence {{objeto.nombre}}")],
        }  # fmt: skip
        return acciones.ejecutar("automatizaciones.crear", self.admin, datos).valor

    def cuentas(self, n):
        Cuenta.objects.bulk_create(
            Cuenta(nombre=f"C{i}", vence=self.HOY + timedelta(days=3), linea=self.propia) for i in range(n)
        )

    def test_lo_ya_disparado_se_descarta_en_la_base(self):
        """Banco de carga 2026-10-31: un tick con la ventana ya disparada hace las mismas consultas con N que con 3N."""
        regla = self.regla_de_fecha()
        self.cuentas(3)
        self.assertEqual(programados.procesar_fechas(self.HOY), 3)
        chico = consultas(lambda: programados.procesar_fechas(self.HOY))
        self.cuentas(6)
        self.assertEqual(programados.procesar_fechas(self.HOY), 6)
        self.assertEqual(consultas(lambda: self.assertEqual(programados.procesar_fechas(self.HOY), 0)), chico)
        self.assertEqual(EjecucionDeRegla.objects.filter(regla=regla).count(), 9)

    def test_la_clave_en_la_base_es_la_misma_con_fecha_y_hora(self):
        """Banco de carga 2026-10-31: la clave armada en SQL usa la zona del proyecto, como _fecha_de."""
        self.regla_de_fecha(campo="alta", dias=0)
        Cuenta.objects.create(nombre="Tarde", alta=datetime(2026, 11, 10, 23, 30, tzinfo=MX), linea=self.propia)
        self.assertEqual(programados.procesar_fechas(self.HOY), 1)
        self.assertEqual(programados.procesar_fechas(self.HOY), 0)


class PurgaTests(Motor):
    def evento(self, dias):
        evento = Evento.objects.create(nombre="fichas.creada")
        Evento.objects.filter(pk=evento.pk).update(fecha=timezone.now() - timedelta(days=dias))
        return evento

    def test_no_borra_lo_pendiente(self):
        """Banco de carga 2026-10-31: la purga respeta la marca del lector, la retención y las ejecuciones vivas."""
        viejo, de_viva, de_hecha = self.evento(200), self.evento(200), self.evento(200)
        reciente = self.evento(5)
        sin_leer = self.evento(200)
        regla = self.regla(pasos=[])
        EjecucionDeRegla.objects.create(regla=regla, clave_disparo="a", evento=de_viva, estado=Estado.ESPERANDO)
        hecha = EjecucionDeRegla.objects.create(regla=regla, clave_disparo="b", evento=de_hecha, estado=Estado.HECHA)
        self.assertEqual(purgar_eventos(90), 0)  # sin lector, todo está sin leer
        Avance.objects.create(lector="eventos", ultimo_evento=reciente.pk)
        self.assertEqual(purgar_eventos(90, lote=1), 2)
        quedan = set(Evento.objects.values_list("pk", flat=True))
        self.assertEqual(quedan, {de_viva.pk, reciente.pk, sin_leer.pk})
        self.assertNotIn(viejo.pk, quedan)
        hecha.refresh_from_db()
        self.assertIsNone(hecha.evento_id)

    def test_retencion_configurable_y_comando(self):
        """Banco de carga 2026-10-31: AUTOMATIZACIONES_RETENCION_DIAS y `automatizaciones purgar`."""
        self.evento(40)
        Avance.objects.create(lector="eventos", ultimo_evento=self.evento(10).pk)
        with self.settings(DJANGOM={"AUTOMATIZACIONES_RETENCION_DIAS": 30}):
            self.assertEqual(purgar_eventos(), 1)
        salida = mock.MagicMock()
        call_command("automatizaciones", "purgar", "--dias", "5", stdout=salida)
        self.assertEqual(Evento.objects.count(), 0)


class CorreoTests(Motor):
    def test_una_conexion_para_todos_y_uno_que_falla_no_tumba_a_los_demas(self):
        """Banco de carga 2026-10-31: send_mail por persona abría una conexión SMTP por cada una."""
        personas = [User.objects.create_user(f"u{i}", email=f"u{i}@ejemplo.mx") for i in range(4)]
        regla = self.regla([{"tipo": "notificar", "titulo": "T", "texto": "X", "usuarios": [p.pk for p in personas],
                             "correo": True}])  # fmt: skip
        from django.core.mail.backends.locmem import EmailBackend

        abiertas, original = [], EmailBackend.send_messages

        def falla_uno(backend, mensajes):
            abiertas.append(id(backend))
            if mensajes[0].to == ["u2@ejemplo.mx"]:
                raise OSError("buzón caído")
            return original(backend, mensajes)

        with mock.patch.object(EmailBackend, "send_messages", falla_uno), self.assertLogs("djangom.automatizaciones"):
            ejecucion = motor.correr(motor.crear_disparo_de(regla, "c", {}))
        salida = ejecucion.pasos_ejecutados.get().salida
        self.assertEqual((salida["correos"], salida["correos_fallidos"]), (3, 1))
        self.assertEqual(len(set(abiertas)), 1)
        self.assertEqual(sorted(m.to[0] for m in mail.outbox), ["u0@ejemplo.mx", "u1@ejemplo.mx", "u3@ejemplo.mx"])


class BackendQueSeCae:
    """Como el backend SMTP de Django: una conexión muerta sigue «abierta» y todo envío por ella falla hasta cerrarla.
    El 2.º mensaje la tumba con SMTPServerDisconnected."""

    enviados: list = []

    def __init__(self, **kwargs):
        self.abierta = self.muerta = False

    def open(self):
        if self.abierta:
            return False
        self.abierta, self.muerta = True, False
        return True

    def close(self):
        self.abierta = self.muerta = False

    def send_messages(self, mensajes):
        nueva = self.open()
        try:
            if self.muerta:
                raise smtplib.SMTPServerDisconnected("Connection unexpectedly closed")
            if mensajes[0].to == ["u1@ejemplo.mx"]:
                self.muerta = True
                raise smtplib.SMTPServerDisconnected("Connection unexpectedly closed")
            BackendQueSeCae.enviados += [m.to[0] for m in mensajes]
            return len(mensajes)
        finally:
            if nueva:
                self.close()


class CorreoCortadoTests(Motor):
    @override_settings(EMAIL_BACKEND="tests.test_automatizaciones_carga.BackendQueSeCae")
    def test_si_el_servidor_corta_a_media_lista_los_siguientes_salen(self):
        """Consejo 2026-10-31: con una sola conexión, un SMTPServerDisconnected en el 2.º correo tumbaba a todos los
        siguientes; ahora la conexión se cierra y se reabre y el 3.º sale."""
        BackendQueSeCae.enviados = []
        personas = [User.objects.create_user(f"u{i}", email=f"u{i}@ejemplo.mx") for i in range(3)]
        regla = self.regla([{"tipo": "notificar", "titulo": "T", "texto": "X", "usuarios": [p.pk for p in personas],
                             "correo": True}])  # fmt: skip
        with self.assertLogs("djangom.automatizaciones"):
            ejecucion = motor.correr(motor.crear_disparo_de(regla, "c", {}))
        salida = ejecucion.pasos_ejecutados.get().salida
        self.assertEqual((salida["correos"], salida["correos_fallidos"]), (2, 1))
        self.assertEqual(BackendQueSeCae.enviados, ["u0@ejemplo.mx", "u2@ejemplo.mx"])


class HistorialTests(Motor):
    def test_periodo_por_rango_de_momentos_y_sin_conteo_si_no_se_llena(self):
        """Banco de carga 2026-10-31: creada__date no usa el índice (regla, creada); el corte del día es el mismo."""
        regla = self.regla(pasos=[])
        dentro = datetime(2026, 10, 1, 0, 0, tzinfo=MX)
        for clave, creada in (("a", dentro), ("b", datetime(2026, 9, 30, 23, 59, tzinfo=MX)),
                              ("c", datetime(2026, 10, 31, 23, 59, tzinfo=MX)),
                              ("d", datetime(2026, 11, 1, 0, 0, tzinfo=MX))):  # fmt: skip
            EjecucionDeRegla.objects.create(regla=regla, clave_disparo=clave, creada=creada)
        datos = {"desde": "2026-10-01", "hasta": "2026-10-31"}
        with CaptureQueriesContext(connection) as capturadas:
            r = acciones.ejecutar("automatizaciones.ejecuciones", self.jefa, datos).valor
        self.assertEqual((r["total"], r["ocultas"]), (2, 0))
        self.assertEqual(
            sorted(e["id"] for e in r["ejecuciones"]),
            sorted(EjecucionDeRegla.objects.filter(clave_disparo__in="ac").values_list("pk", flat=True)),
        )
        self.assertFalse(any("COUNT(" in q["sql"] and "dm_automatizaciones" in q["sql"] for q in capturadas))
        r = acciones.ejecutar("automatizaciones.ejecuciones", self.jefa, {**datos, "limite": 1}).valor
        self.assertEqual((r["total"], r["ocultas"]), (2, 1))

    def test_el_listado_no_trae_variables_ni_el_json_de_la_regla(self):
        """Banco de carga (2026-10-31): el historial cargaba `variables` (el cuerpo del webhook, hasta 256 KB) y el
        JSON de la regla por fila sin mostrarlos; el detalle sí los da. Las consultas no crecen con las filas."""
        regla = self.regla(pasos=[])
        grande = {"webhook": {"cuerpo": {"x": "y" * 50_000}}}
        for i in range(5):
            EjecucionDeRegla.objects.create(regla=regla, clave_disparo=f"k{i}", variables=grande)
        with CaptureQueriesContext(connection) as capturadas:
            r = acciones.ejecutar("automatizaciones.ejecuciones", self.jefa, {}).valor
        self.assertEqual(len(r["ejecuciones"]), 5)
        self.assertEqual(r["ejecuciones"][0]["regla"], {"id": regla.pk, "nombre": regla.nombre})
        listado = [q["sql"] for q in capturadas if "ejecucionderegla" in q["sql"]]
        self.assertTrue(listado)
        self.assertFalse(any('"variables"' in q or '"pasos"' in q or '"condiciones"' in q for q in listado))
        n = consultas(lambda: acciones.ejecutar("automatizaciones.ejecuciones", self.jefa, {}))
        EjecucionDeRegla.objects.create(regla=regla, clave_disparo="k9", variables=grande)
        self.assertEqual(consultas(lambda: acciones.ejecutar("automatizaciones.ejecuciones", self.jefa, {})), n)
        detalle = acciones.ejecutar("automatizaciones.ejecucion", self.jefa, {"id": r["ejecuciones"][0]["id"]}).valor
        self.assertEqual(detalle["variables"], grande)
