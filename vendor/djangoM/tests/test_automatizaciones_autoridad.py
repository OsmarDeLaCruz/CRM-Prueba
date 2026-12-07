"""djangom.automatizaciones: la autoridad de quien arma una regla se revisa en un solo punto
(`servicios.revisar_autoridad`), y la llaman crear, editar, activar y rotar el webhook.

Auditoría de seguridad run-1, 2026-11-15. Cada clase lleva el fingerprint de la pista que cierra.
"""

from unittest import mock

from django.contrib.auth.models import User

from djangom import acciones, permisos
from djangom.automatizaciones import servicios
from djangom.automatizaciones.models import Regla
from tests.app_prueba.models import Ficha
from tests.test_automatizaciones import Motor
from tests.test_automatizaciones_e import URLS, post_regla, url

NOTIFICAR = {"tipo": "notificar", "rol": "miron", "titulo": "Pago", "texto": "{{evento.salida.texto}}"}


class RotarWebhookTests(Motor):
    """Auditoría de seguridad run-1, 2026-11-15: `automatizaciones.servicios.rotar_webhook-sin-excede`.

    Quien administra automatizaciones pero solo ve fichas no saca token y secreto de una regla que corre como una
    cuenta que edita fichas: con ellos dispararía la regla con datos propios."""

    def setUp(self):
        self.ajena = self.regla(disparador_tipo="webhook", config={})

    def test_sin_autoridad_no_rota(self):
        for que in ("entrante", "saliente"):
            with self.subTest(que), self.assertRaisesMessage(acciones.ReglaDeNegocio, "tiene «editar» en fichas"):
                acciones.ejecutar("automatizaciones.rotar_webhook", self.corta, {"id": self.ajena.pk, "que": que})
        self.ajena.refresh_from_db()
        self.assertEqual((self.ajena.webhook_token_hash, self.ajena.saliente_secreto), ("", ""))

    def test_con_autoridad_rota(self):
        hecho = acciones.ejecutar("automatizaciones.rotar_webhook", self.jefa, {"id": self.ajena.pk})
        self.assertIn("webhook_token", hecho.valor.secretos)


class EventoSinModuloTests(Motor):
    """Auditoría de seguridad run-1, 2026-11-15:
    `automatizaciones.servicios.excede-sin-permiso-de-modulo-para-disparador-evento`.

    Un disparador por evento pide `ver` del módulo del evento; un patrón sin módulo concreto («*», «c*.creado») o de
    un módulo que djangoM no conoce solo lo arma una persona administradora."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        permisos.registrar_modulo("cobros", "Cobros")

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.admin = User.objects.create_superuser("admin_aut", "admin@example.com", "x")

    def datos(self, evento):
        return {"nombre": "Fuga", "cuenta_id": self.robot.pk, "disparador": {"evento": evento}, "pasos": [NOTIFICAR]}

    def test_evento_de_un_modulo_que_no_ve(self):
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "Tu rol no ve cobros"):
            acciones.ejecutar("automatizaciones.crear", self.jefa, self.datos("cobros.*"))
        self.assertFalse(Regla.objects.exists())

    def test_patron_sin_modulo_concreto_solo_lo_arma_un_admin(self):
        for evento in ("*", "c*.creado", "inventado.algo"):
            with self.subTest(evento), self.assertRaisesMessage(acciones.ReglaDeNegocio, "persona administradora"):
                acciones.ejecutar("automatizaciones.crear", self.jefa, self.datos(evento))
            acciones.ejecutar("automatizaciones.crear", self.admin, self.datos(evento))

    def test_evento_de_un_modulo_que_si_ve(self):
        for evento in ("fichas.creada", "fichas.*"):
            with self.subTest(evento):
                acciones.ejecutar("automatizaciones.crear", self.jefa, self.datos(evento))

    def test_editar_el_disparador_tambien_se_revisa(self):
        regla = acciones.ejecutar("automatizaciones.crear", self.jefa, self.datos("fichas.creada")).valor
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "Tu rol no ve cobros"):
            acciones.ejecutar(
                "automatizaciones.editar", self.jefa, {"id": regla.pk, "disparador": {"evento": "cobros.x"}}
            )


class AlcancePorFilaTests(Motor):
    """Auditoría de seguridad run-1, 2026-11-15: `automatizaciones.servicios.excede-compara-nivel-no-alcance-por-fila`.

    Con el mismo nivel en fichas, la cuenta «todo» ve todas las fichas y la autora solo las suyas: la regla leería
    fichas ajenas y las mandaría a un aviso. Se niega salvo que la autora vea todo el modelo o la cuenta tenga su
    mismo alcance."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()

        def fichas(usuario, qs):
            rol = permisos.rol_de(usuario)
            return (
                qs
                if rol is not None and rol.clave in ("robot_todo", "automatiza_todo")
                else qs.filter(responsable=usuario)
            )

        permisos.registrar_alcance(Ficha, fichas)

    @classmethod
    def setUpTestData(cls):
        permisos.registrar_rol("robot_todo", "Robot todo", {"fichas": "editar"})
        permisos.registrar_rol(
            "automatiza_todo", "Automatiza todo", {"automatizaciones": "administrar", "fichas": "editar"}
        )
        super().setUpTestData()
        cls.todo = acciones.crear_cuenta_de_servicio("todo", "robot_todo")
        cls.gerente = cls.usuario("gerente", "automatiza_todo")

    def datos(self, cuenta):
        paso = {"tipo": "accion", "accion": "fichas.ver", "datos": {"id": self.ajena.pk}}
        return {"nombre": "Leer", "cuenta_id": cuenta.pk, "disparador": {"evento": "fichas.creada"},
                "pasos": [paso, NOTIFICAR]}  # fmt: skip

    def test_cuenta_con_alcance_mas_amplio_se_niega(self):
        with self.assertRaisesMessage(acciones.ReglaDeNegocio, "alcance por fila"):
            acciones.ejecutar("automatizaciones.crear", self.jefa, self.datos(self.todo))
        self.assertFalse(Regla.objects.exists())

    def test_quien_ve_todo_el_modelo_si_la_arma(self):
        acciones.ejecutar("automatizaciones.crear", self.gerente, self.datos(self.todo))
        acciones.ejecutar("automatizaciones.crear", self.gerente, self.datos(self.robot))


@URLS
class ParidadTests(Motor):
    """Auditoría de seguridad run-1, 2026-11-15: las cuatro pistas de autoridad. Cada ruta que crea, edita, activa o
    rota una regla, por acción o por pantalla, pasa por `servicios.revisar_autoridad`."""

    def setUp(self):
        self.regla_web = self.regla(disparador_tipo="webhook", config={}, activa=False)
        veto = mock.patch.object(servicios, "revisar_autoridad", return_value=["Veto de la prueba."])
        self.revisar = veto.start()
        self.addCleanup(veto.stop)

    def test_acciones(self):
        rutas = {
            "automatizaciones.crear": {"nombre": "N", "cuenta_id": self.robot.pk, "disparador": {"evento": "fichas.creada"},
                                       "pasos": [self.paso_crear("x")]},
            "automatizaciones.editar": {"id": self.regla_web.pk, "nombre": "Otro"},
            "automatizaciones.activar": {"id": self.regla_web.pk},
            "automatizaciones.rotar_webhook": {"id": self.regla_web.pk},
        }  # fmt: skip
        for nombre, datos in rutas.items():
            with self.subTest(nombre), self.assertRaisesMessage(acciones.ReglaDeNegocio, "Veto de la prueba."):
                acciones.ejecutar(nombre, self.jefa, datos)
        self.assertEqual(self.revisar.call_count, len(rutas))

    def test_pantallas(self):
        self.client.force_login(self.jefa)
        self.client.post(url("nueva"), post_regla(self.robot, self.linea))
        self.client.post(url("editar", self.regla_web.pk), post_regla(self.robot, self.linea))
        self.client.post(url("activar", self.regla_web.pk))
        self.client.post(url("rotar", self.regla_web.pk), {"que": "entrante"})
        self.assertEqual(self.revisar.call_count, 4)
        self.assertEqual(Regla.objects.count(), 1)
        self.regla_web.refresh_from_db()
        self.assertEqual((self.regla_web.activa, self.regla_web.webhook_token_hash), (False, ""))


class BotAlcancePorFilaTests(AlcancePorFilaTests):
    """Consejo sobre 0.13.0: `_validar_bot` revisaba la autoridad con una regla sin pasos, así que el alcance por fila
    nunca entraba. Una autora que solo ve sus fichas armaba un bot con la cuenta «todo» y `ver: fichas.*`, y el bot le
    servía a un cliente anónimo fichas que ella no ve. Ahora lo que abre `bot.alcance` entra a la revisión."""

    def bot(self, usuario, cuenta, alcance):
        datos = {"nombre": "Bot", "cuenta_id": cuenta.pk, "alcance": alcance}
        return acciones.ejecutar("automatizaciones.crear_bot", usuario, datos)

    def test_bot_con_cuenta_de_alcance_mas_amplio_se_niega(self):
        for alcance in ({"ver": ["fichas.*"], "mover": []}, {"ver": ["*"], "mover": ["*"]}):
            with self.subTest(alcance=alcance), self.assertRaisesMessage(acciones.ReglaDeNegocio, "alcance por fila"):
                self.bot(self.jefa, self.todo, alcance)

    def test_bot_que_no_abre_el_modulo_o_con_quien_ve_todo_pasa(self):
        self.bot(self.jefa, self.todo, {"ver": ["automatizaciones.listar"], "mover": []})
        self.bot(self.jefa, self.todo, {"ver": ["fichas.*"], "mover": [], "negar": ["fichas.*"]})
        self.bot(self.gerente, self.todo, {"ver": ["fichas.*"], "mover": []})
