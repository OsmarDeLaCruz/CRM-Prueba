"""djangom.automatizaciones, fase C (docs/automatizaciones.md): esperas y aprobación.

Sin proyecto de origen (incubación). Lo que cuidan las pruebas sale del diseño y del brief de la fase: una espera es
una fila con `reanudar_en`, no un sleep, y una regla pausada mientras espera no sigue; una aprobación es decisión de
una persona: ningún agente (MCP, CLI, asistente, otra automatización) ni cuenta de servicio aprueba, solo deciden sus
aprobadores, una sola vez, y de dos decisiones a la vez gana una.
"""

from datetime import datetime, timedelta
from unittest import mock
from zoneinfo import ZoneInfo

from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.test import override_settings
from django.utils import timezone

from djangom import acciones, permisos
from djangom.acciones.models import Evento
from djangom.automatizaciones import motor, servicios
from djangom.automatizaciones.models import Aprobacion, Aviso, Estado, EstadoAprobacion, Regla
from tests.app_prueba.models import Ficha
from tests.paginas import recorrer
from tests.test_automatizaciones import Motor

MX = ZoneInfo("America/Mexico_City")


def en(momento):
    return mock.patch("django.utils.timezone.now", return_value=momento)


class EsperaTests(Motor):
    def esperar(self, variables=None, **paso):
        regla = self.regla([{"tipo": "esperar", **paso}, self.paso_crear("Tras la espera")])
        return regla, motor.correr(motor.crear_disparo_de(regla, "prueba", variables or {}))

    def test_por_duracion_retoma_en_el_tick(self):
        antes = timezone.now()
        regla, ejecucion = self.esperar(duracion={"horas": 2, "minutos": 30})
        self.assertEqual((ejecucion.estado, ejecucion.paso_actual), (Estado.ESPERANDO, 1))
        self.assertAlmostEqual(
            ejecucion.reanudar_en, antes + timedelta(hours=2, minutes=30), delta=timedelta(seconds=5)
        )
        motor.procesar_eventos()
        ejecucion.refresh_from_db()
        self.assertEqual(ejecucion.estado, Estado.ESPERANDO)
        with en(antes + timedelta(hours=2, minutes=31)):
            motor.tick()
        ejecucion.refresh_from_db()
        self.assertEqual((ejecucion.estado, ejecucion.reanudar_en), (Estado.HECHA, None))
        self.assertTrue(Ficha.objects.filter(titulo="Tras la espera").exists())
        # El paso de espera queda una sola vez en el historial: retomar empieza en el paso siguiente.
        self.assertEqual(list(ejecucion.pasos_ejecutados.values_list("tipo", flat=True)), ["esperar", "accion"])

    def test_hasta_una_fecha_de_variable(self):
        with en(datetime(2026, 11, 4, 9, 0, tzinfo=MX)):
            _, ejecucion = self.esperar({"objeto": {"vence": "2026-11-05T10:00:00-06:00"}}, hasta="{{objeto.vence}}")
        self.assertEqual(ejecucion.estado, Estado.ESPERANDO)
        self.assertEqual(ejecucion.reanudar_en, datetime(2026, 11, 5, 10, 0, tzinfo=MX))
        with en(datetime(2026, 11, 5, 9, 59, tzinfo=MX)):
            motor.procesar_eventos()
        ejecucion.refresh_from_db()
        self.assertEqual(ejecucion.estado, Estado.ESPERANDO)
        with en(datetime(2026, 11, 5, 10, 0, 30, tzinfo=MX)):
            motor.procesar_eventos()
        ejecucion.refresh_from_db()
        self.assertEqual(ejecucion.estado, Estado.HECHA)

    @override_settings(TIME_ZONE="America/Mexico_City")
    def test_hasta_una_fecha_sola_es_el_inicio_del_dia_local(self):
        with en(datetime(2026, 11, 4, 9, 0, tzinfo=MX)):
            _, ejecucion = self.esperar(hasta="2026-11-06")
        self.assertEqual(ejecucion.reanudar_en, datetime(2026, 11, 6, 0, 0, tzinfo=MX))

    def test_editar_la_regla_mientras_espera_la_detiene(self):
        """Revisión de la integración C+D+F (2026-10-31): retomaba por índice sobre los pasos nuevos y caía en otro."""
        antes = timezone.now()
        regla, ejecucion = self.esperar(duracion={"horas": 1})
        nuevos = [self.paso_crear("Nuevo"), {"tipo": "esperar", "duracion": {"horas": 1}},
                  self.paso_crear("Tras la espera")]  # fmt: skip
        acciones.ejecutar("automatizaciones.editar", self.jefa, {"id": regla.pk, "pasos": nuevos})
        with en(antes + timedelta(hours=2)):
            motor.tick()
        ejecucion.refresh_from_db()
        self.assertEqual(ejecucion.estado, Estado.FALLIDA)
        self.assertIn("La regla se editó mientras esta ejecución estaba a medias (versión 1 → 2)", ejecucion.error)
        self.assertFalse(Ficha.objects.filter(titulo__in=["Nuevo", "Tras la espera"]).exists())
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "reintentarla correría pasos fuera de orden"):
            acciones.ejecutar("automatizaciones.reintentar", self.jefa, {"id": ejecucion.pk})

    def test_hasta_pasado_sigue_de_inmediato(self):
        _, ejecucion = self.esperar(hasta="2020-01-01T00:00:00+00:00")
        self.assertEqual(ejecucion.estado, Estado.HECHA)
        self.assertTrue(ejecucion.pasos_ejecutados.get(tipo="esperar").salida["inmediata"])
        self.assertTrue(Ficha.objects.filter(titulo="Tras la espera").exists())

    def test_tope_de_la_espera(self):
        _, ejecucion = self.esperar({"x": "2099-01-01"}, hasta="{{x}}")
        self.assertEqual(ejecucion.estado, Estado.FALLIDA)
        self.assertIn("tope de 365 días", ejecucion.error)
        _, ejecucion = self.esperar({"x": "pronto"}, hasta="{{x}}")
        self.assertEqual(ejecucion.estado, Estado.FALLIDA)
        self.assertIn("no es una fecha ISO", ejecucion.error)
        with override_settings(DJANGOM={"AUTOMATIZACIONES_ESPERA_MAX_DIAS": 1}):
            _, ejecucion = self.esperar(duracion={"dias": 2})
        self.assertEqual(ejecucion.estado, Estado.FALLIDA)
        base = {"nombre": "x", "cuenta_id": self.robot.pk, "disparador": {"evento": "fichas.creada"}}
        malos = {
            "pasa el tope": ({"duracion": {"dias": 400}}, acciones.ReglaDeNegocio),
            "fecha literal pasa el tope": ({"hasta": "2099-01-01"}, acciones.ReglaDeNegocio),
            "los dos": ({"duracion": {"dias": 1}, "hasta": "2026-11-05"}, acciones.EntradaInvalida),
            "ninguno": ({}, acciones.EntradaInvalida),
            "cero": ({"duracion": {"dias": 0}}, acciones.EntradaInvalida),
            "no es fecha": ({"hasta": "mañana"}, acciones.EntradaInvalida),
            "campo de más": ({"duracion": {"semanas": 1}}, acciones.EntradaInvalida),
        }
        for caso, (paso, error) in malos.items():
            with self.subTest(caso), self.assertRaises(error):
                acciones.ejecutar("automatizaciones.crear", self.jefa,
                                  {**base, "pasos": [{"tipo": "esperar", **paso}]})  # fmt: skip

    def test_regla_pausada_durante_la_espera_termina_cancelada(self):
        regla, ejecucion = self.esperar(duracion={"minutos": 10})
        acciones.ejecutar("automatizaciones.pausar", self.jefa, {"id": regla.pk})
        with en(timezone.now() + timedelta(minutes=11)):
            motor.procesar_eventos()
        ejecucion.refresh_from_db()
        self.assertEqual((ejecucion.estado, ejecucion.error), (Estado.CANCELADA, "La regla está pausada."))
        self.assertFalse(Ficha.objects.filter(titulo="Tras la espera").exists())

    def test_cancelar_una_espera(self):
        _, ejecucion = self.esperar(duracion={"minutos": 10})
        with self.assertRaises(acciones.SinPermiso):
            acciones.ejecutar("automatizaciones.cancelar", self.lector, {"id": ejecucion.pk})
        hecho = acciones.ejecutar("automatizaciones.cancelar", self.operador, {"id": ejecucion.pk})
        ejecucion.refresh_from_db()
        self.assertEqual((ejecucion.estado, ejecucion.error), (Estado.CANCELADA, "Cancelada por operador."))
        self.assertTrue(
            Evento.objects.filter(nombre="automatizaciones.cancelada", ejecucion_id=hecho.ejecucion).exists()
        )
        with en(timezone.now() + timedelta(minutes=11)):
            motor.procesar_eventos()
        ejecucion.refresh_from_db()
        self.assertEqual(ejecucion.estado, Estado.CANCELADA)
        self.assertFalse(Ficha.objects.filter(titulo="Tras la espera").exists())
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "esta está «cancelada»"):
            acciones.ejecutar("automatizaciones.cancelar", self.operador, {"id": ejecucion.pk})


class AprobacionTests(Motor):
    @classmethod
    def setUpTestData(cls):
        permisos.registrar_rol("recibe", "Recibe avisos", {"avisos": "ver"})
        permisos.registrar_rol("gerencia", "Gerencia", {"avisos": "ver"})
        super().setUpTestData()
        cls.ana = cls.usuario("ana", "recibe")
        cls.beto = cls.usuario("beto", "recibe")
        cls.carla = cls.usuario("carla", "recibe")  # recibe avisos, pero no es aprobadora
        cls.gere = cls.usuario("gere", "gerencia")
        cls.bot_gerencia = acciones.crear_cuenta_de_servicio("bot gerencia", "gerencia")
        cls.admin = User.objects.create_superuser("admin")

    def pedir(self, **paso):
        datos = {"tipo": "aprobacion", "usuarios": [self.ana.pk, self.beto.pk, self.robot.pk],
                 "titulo": "Aprobar {{evento.texto}}", "texto": "Revisa la ficha {{evento.id}}", **paso}  # fmt: skip
        regla = self.regla([datos, self.paso_crear("{{aprobacion.decision}} por {{aprobacion.decidida_por}}")])
        ejecucion = motor.correr(motor.crear_disparo_de(regla, "prueba", {"evento": {"id": 4, "texto": "ficha"}}))
        return ejecucion, Aprobacion.objects.filter(ejecucion=ejecucion).first()

    def decidir(self, accion, usuario, aprobacion, **datos):
        with self.captureOnCommitCallbacks(execute=True):
            return acciones.ejecutar(f"automatizaciones.{accion}", usuario, {"id": aprobacion.pk, **datos})

    def test_pide_y_avisa_a_las_personas(self):
        ejecucion, aprobacion = self.pedir(rol="gerencia")
        self.assertEqual((ejecucion.estado, ejecucion.paso_actual), (Estado.APROBACION, 1))
        self.assertEqual(ejecucion.reanudar_en, aprobacion.caduca_en)
        self.assertAlmostEqual(aprobacion.caduca_en, timezone.now() + timedelta(hours=72), delta=timedelta(seconds=5))
        # Ni la cuenta de la regla (robot) ni otra cuenta de servicio del rol son aprobadoras.
        esperados = {self.ana.pk, self.beto.pk, self.gere.pk}
        self.assertEqual(set(aprobacion.aprobadores.values_list("pk", flat=True)), esperados)
        avisos = Aviso.objects.filter(ejecucion=ejecucion)
        self.assertEqual(set(avisos.values_list("usuario", flat=True)), esperados)
        aviso = avisos.get(usuario=self.ana)
        self.assertEqual((aviso.titulo, aviso.texto, aviso.enlace),
                         ("Aprobar ficha", "Revisa la ficha 4", f"/automatizaciones/aprobaciones/{aprobacion.pk}/"))  # fmt: skip
        propias = acciones.ejecutar("automatizaciones.aprobaciones", self.ana, {}).salida
        self.assertEqual([a["id"] for a in propias["aprobaciones"]], [aprobacion.pk])
        self.assertEqual(acciones.ejecutar("automatizaciones.aprobaciones", self.carla, {}).salida["total"], 0)
        with self.assertRaises(acciones.SinPermiso):
            acciones.ejecutar("automatizaciones.aprobaciones", self.captura, {})

    def test_aprobaciones_pagina(self):
        self.pedir()
        self.pedir()
        recorrer(self, "automatizaciones.aprobaciones", self.ana, {}, "aprobaciones")

    def test_aprobar_retoma_desde_el_paso_siguiente(self):
        ejecucion, aprobacion = self.pedir()
        hecho = self.decidir("aprobar", self.ana, aprobacion)
        ejecucion.refresh_from_db()
        aprobacion.refresh_from_db()
        self.assertEqual(ejecucion.estado, Estado.HECHA)
        self.assertEqual((aprobacion.estado, aprobacion.decidida_por), (EstadoAprobacion.APROBADA, self.ana))
        self.assertTrue(Ficha.objects.filter(titulo="aprobada por ana", responsable=self.robot).exists())
        self.assertEqual(ejecucion.variables["aprobacion"]["decidida_por_id"], self.ana.pk)
        self.assertTrue(
            Evento.objects.filter(nombre="automatizaciones.aprobada", ejecucion_id=hecho.ejecucion).exists()
        )
        self.assertEqual(acciones.ejecutar("automatizaciones.aprobaciones", self.beto, {}).salida["total"], 0)

    def test_rechazar_cancela_con_motivo(self):
        ejecucion, aprobacion = self.pedir()
        with self.assertRaises(acciones.EntradaInvalida):
            self.decidir("rechazar", self.beto, aprobacion)
        with self.assertRaises(acciones.ReglaDeNegocio):
            self.decidir("rechazar", self.beto, aprobacion, motivo="   ")
        self.decidir("rechazar", self.beto, aprobacion, motivo="Muy caro")
        ejecucion.refresh_from_db()
        self.assertEqual((ejecucion.estado, ejecucion.error), (Estado.CANCELADA, "Rechazada por beto: Muy caro"))
        self.assertEqual(ejecucion.variables["aprobacion"]["decision"], "rechazada")
        self.assertEqual(Ficha.objects.filter(responsable=self.robot).count(), 0)

    def test_solo_sus_aprobadores(self):
        _, aprobacion = self.pedir()
        for quien in (self.carla, self.admin):
            with self.subTest(quien.username), self.assertRaises(acciones.NoEncontrado):
                self.decidir("aprobar", quien, aprobacion)
        with self.assertRaises(acciones.SinPermiso):
            self.decidir("aprobar", self.jefa, aprobacion)  # administra reglas, pero no recibe avisos
        aprobacion.refresh_from_db()
        self.assertEqual(aprobacion.estado, EstadoAprobacion.PENDIENTE)

    def test_ningun_agente_aprueba(self):
        _, aprobacion = self.pedir()
        for via in ("mcp", "cli", "asistente", "automatizacion", "rest"):
            for accion, datos in (("aprobar", {}), ("rechazar", {"motivo": "x"})):
                with self.subTest(via=via, accion=accion), self.assertRaises(acciones.FueraDeAlcance):
                    acciones.ejecutar(f"automatizaciones.{accion}", self.ana, {"id": aprobacion.pk, **datos}, via=via)
        aprobacion.refresh_from_db()
        self.assertEqual(aprobacion.estado, EstadoAprobacion.PENDIENTE)
        # Una cuenta de servicio tampoco, ni por la pantalla.
        aprobacion.aprobadores.add(self.bot_gerencia)
        with self.assertRaises(acciones.FueraDeAlcance):
            self.decidir("aprobar", self.bot_gerencia, aprobacion)

    def test_una_regla_no_aprueba_ni_tiene_aprobadores_de_servicio(self):
        base = {"nombre": "x", "cuenta_id": self.robot.pk, "disparador": {"evento": "fichas.creada"}}
        malos = {
            "paso aprobar": {"tipo": "accion", "accion": "automatizaciones.aprobar", "datos": {"id": 1}},
            "paso rechazar": {"tipo": "accion", "accion": "automatizaciones.rechazar", "datos": {"id": 1, "motivo": "x"}},
            "aprobador de servicio": {"tipo": "aprobacion", "usuarios": [self.robot.pk], "titulo": "x"},
            "rol inexistente": {"tipo": "aprobacion", "rol": "nadie", "titulo": "x"},
            "caducidad de más": {"tipo": "aprobacion", "usuarios": [self.ana.pk], "titulo": "x", "caduca_horas": 9000},
        }  # fmt: skip
        for caso, paso in malos.items():
            with self.subTest(caso), self.assertRaises(acciones.ReglaDeNegocio):
                acciones.ejecutar("automatizaciones.crear", self.jefa, {**base, "pasos": [paso]})
        with self.assertRaises(acciones.EntradaInvalida):
            acciones.ejecutar("automatizaciones.crear", self.jefa,
                              {**base, "pasos": [{"tipo": "aprobacion", "titulo": "sin a quién"}]})  # fmt: skip
        # Armada a mano (sin pasar por la validación), el paso tampoco aprueba: corre por la vía «automatizacion».
        ejecucion, aprobacion = self.pedir()
        Regla.objects.create(nombre="Tramposa", activa=True, cuenta=self.bot_gerencia, disparador_config={"evento": "x"},
                             pasos=[{"tipo": "accion", "accion": "automatizaciones.aprobar",
                                     "datos": {"id": aprobacion.pk}}])  # fmt: skip
        tramposa = Regla.objects.get(nombre="Tramposa")
        resultado = motor.correr(motor.crear_disparo_de(tramposa, "prueba", {}))
        self.assertEqual(resultado.estado, Estado.FALLIDA)
        self.assertIn("negada", resultado.error)
        aprobacion.refresh_from_db()
        self.assertEqual(aprobacion.estado, EstadoAprobacion.PENDIENTE)

    def test_sin_aprobadores_personas_falla(self):
        ejecucion, aprobacion = self.pedir(usuarios=[self.robot.pk, self.bot_gerencia.pk])
        self.assertEqual(ejecucion.estado, Estado.FALLIDA)
        self.assertIn("No hay a quién", ejecucion.error)
        self.assertIsNone(aprobacion)

    def test_doble_decision(self):
        _, aprobacion = self.pedir()
        self.decidir("aprobar", self.ana, aprobacion)
        for quien in (self.ana, self.beto):
            with self.subTest(quien.username), self.assertRaisesMessage(acciones.ReglaDeNegocio, "ya está «aprobada»"):
                self.decidir("rechazar", quien, aprobacion, motivo="tarde")
        self.assertEqual(Ficha.objects.filter(responsable=self.robot).count(), 1)

    def test_dos_decisiones_a_la_vez_gana_una(self):
        """Beto rechaza entre que Ana lee la aprobación y la decide: el update condicionado deja pasar solo a uno."""
        ejecucion, aprobacion = self.pedir()
        real = timezone.now
        rival = []

        def ahora():
            if not rival:
                rival.append(True)
                servicios.rechazar(self.beto, aprobacion.pk, "Gano yo")
            return real()

        # Directo al servicio: por el ejecutor, el error de Ana revertiría también la decisión de Beto, que corre en
        # su misma transacción.
        with mock.patch("django.utils.timezone.now", side_effect=ahora):
            with self.assertRaisesMessage(ValidationError, "ya está «rechazada»"):
                servicios.aprobar(self.ana, aprobacion.pk)
        aprobacion.refresh_from_db()
        ejecucion.refresh_from_db()
        self.assertEqual((aprobacion.estado, aprobacion.decidida_por), (EstadoAprobacion.RECHAZADA, self.beto))
        self.assertEqual(ejecucion.estado, Estado.CANCELADA)

    def test_caducada_se_rechaza(self):
        ejecucion, aprobacion = self.pedir(caduca_horas=24)
        despues = timezone.now() + timedelta(hours=25)
        with en(despues), self.assertRaisesMessage(acciones.ReglaDeNegocio, "caducó"):
            self.decidir("aprobar", self.ana, aprobacion)
        with en(despues):
            self.assertEqual(acciones.ejecutar("automatizaciones.aprobaciones", self.ana, {}).salida["total"], 0)
            motor.procesar_eventos()
        aprobacion.refresh_from_db()
        ejecucion.refresh_from_db()
        self.assertEqual(aprobacion.estado, EstadoAprobacion.CADUCADA)
        self.assertEqual((ejecucion.estado, ejecucion.error), (Estado.CANCELADA, "La aprobación caducó sin decisión."))
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "ya está «caducada»"):
            self.decidir("aprobar", self.ana, aprobacion)

    def test_caducada_continua(self):
        ejecucion, aprobacion = self.pedir(caduca_horas=1, al_caducar="continuar")
        with en(timezone.now() + timedelta(hours=2)):
            motor.tick()
        ejecucion.refresh_from_db()
        self.assertEqual(ejecucion.estado, Estado.HECHA)
        self.assertEqual(ejecucion.variables["aprobacion"]["decision"], "caducada")
        self.assertTrue(Ficha.objects.filter(titulo="caducada por ").exists())

    def test_cancelar_en_aprobacion(self):
        ejecucion, aprobacion = self.pedir()
        acciones.ejecutar("automatizaciones.cancelar", self.operador, {"id": ejecucion.pk})
        ejecucion.refresh_from_db()
        aprobacion.refresh_from_db()
        self.assertEqual((ejecucion.estado, aprobacion.estado), (Estado.CANCELADA, EstadoAprobacion.CANCELADA))
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "ya está «cancelada»"):
            self.decidir("aprobar", self.ana, aprobacion)
        self.assertEqual(acciones.ejecutar("automatizaciones.aprobaciones", self.ana, {}).salida["total"], 0)
