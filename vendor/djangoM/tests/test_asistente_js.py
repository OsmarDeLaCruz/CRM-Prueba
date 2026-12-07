"""asistente.js en Chromium con Playwright (DJANGOM_NAVEGADOR=1), 2026-11-01.

Sin proyecto de origen (incubación). Lo que cuida: el chat manda sin recargar (botón y Enter) a la misma conversación,
pega la respuesta y la acción usada, y el botón Aprobar de una confirmación corre la acción una vez y pega lo que sigue.
El cliente de Anthropic va simulado a nivel de módulo: el servidor en vivo corre en otro hilo del mismo proceso.
"""

from types import SimpleNamespace
from unittest import mock

from django.contrib.auth.models import User
from django.test import override_settings

from djangom import permisos
from djangom.acciones import registro
from djangom.agente import cliente
from djangom.asistente.models import Conversacion
from djangom.permisos import registro as registro_permisos
from djangom.pruebas.navegador import EnNavegador
from tests.app_prueba.models import Ficha, Linea
from tests.navegador_util import Retener
from tests.test_acciones import NOMBRES, _registrar_acciones
from tests.test_agente import CON_LLAVE, respuesta, texto, uso

AJUSTES = {
    **CON_LLAVE,
    "ACCIONES_AGENTES": {"ver": ["*"], "mover": ["*"], "confirmar": ["fichas.crear"]},
}


@override_settings(ROOT_URLCONF="tests.plataforma_urls", DJANGOM=AJUSTES)
class AsistenteEnNavegador(EnNavegador):
    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(registro_permisos.restaurar, registro_permisos.copia())
        permisos.registrar_modulo("fichas", "Fichas")
        permisos.registrar_alcance(Ficha, permisos.solo_lo_mio("responsable"))
        permisos.registrar_rol("charla", "Charla", {"fichas": "editar", "agentes": "editar", "asistente": "editar"})
        _registrar_acciones()
        for nombre in NOMBRES:
            cls.addClassCleanup(registro.quitar, nombre)
        super().setUpClass()

    def setUp(self):
        super().setUp()
        permisos.sincronizar()
        self.linea = Linea.objects.create(nombre="Mostrador")
        self.ana = User.objects.create_user("ana_chat")
        permisos.asignar_rol(self.ana, "charla")
        self.api = mock.Mock()
        for parche in (mock.patch.object(cliente, "crear_cliente", return_value=SimpleNamespace(messages=self.api)),
                       mock.patch.object(cliente, "dormir")):  # fmt: skip
            parche.start()
            self.addCleanup(parche.stop)

    def test_enviar_y_aprobar_sin_recargar(self):
        crear = uso("t1", "fichas__crear", {"titulo": "Desde el chat", "linea_id": self.linea.pk})
        self.api.create.side_effect = [
            respuesta(texto("Hola, ¿en qué te ayudo?")),
            respuesta(crear, stop="tool_use"),
            respuesta(texto("Queda por aprobar.")),
            respuesta(texto("Hecho: creé la ficha.")),
        ]
        p = self.abrir("/asistente/", self.ana)
        p.evaluate("() => { window.sinRecargar = true; }")  # se pierde si la página recarga
        lista = p.locator("[data-asistente-mensajes]")
        form = p.locator("form[data-asistente-principal]")
        campo = form.locator("textarea[name=texto]")
        asentados = lista.locator(":scope > .dm-asistente-mensaje:not([data-pendiente])")

        def mensajes(desde=0):
            return asentados.evaluate_all(
                "(lis, d) => lis.slice(d).map((li) => [li.dataset.rol,"
                " ((li.querySelector('.dm-asistente-texto') || {}).textContent || '').trim()])",
                desde,
            )

        def pasos(li):
            return li.locator(".dm-asistente-paso summary").evaluate_all(
                "(ss) => ss.map((s) => [s.querySelector('code').textContent, s.querySelector('.dm-chip').textContent])"
            )

        def esperar_asentados(n):
            p.wait_for_function(
                "(n) => document.querySelectorAll('[data-asistente-mensajes] > .dm-asistente-mensaje:not([data-pendiente])')"
                ".length >= n",
                arg=n,
            )

        # Mientras el servidor contesta, el mensaje provisional; luego, la conversación asentada.
        retener = Retener(p, r"/asistente/")
        campo.fill("Hola")
        form.locator("button[type=submit]").click()
        self.assertTrue(retener.esperar(), "el chat no mandó el mensaje")
        provisional = lista.locator(":scope > [data-pendiente]").evaluate_all(
            "(lis) => lis.map((li) => ((li.querySelector('.dm-asistente-texto') || {}).textContent || '').trim())"
        )
        self.assertEqual(provisional, ["Pensando…"])
        retener.soltar()
        esperar_asentados(2)
        self.assertEqual(mensajes(), [["usuario", "Hola"], ["asistente", "Hola, ¿en qué te ayudo?"]])
        c = Conversacion.objects.get()
        conversacion = form.locator("[name=conversacion]")
        self.assertEqual(conversacion.input_value(), str(c.pk))
        self.assertEqual(p.evaluate("() => location.pathname"), f"/asistente/{c.pk}/")
        self.assertEqual(campo.input_value(), "")
        # Enter manda a la misma conversación; la acción queda por aprobar, con su botón.
        campo.fill("Crea una ficha")
        campo.press("Enter")
        esperar_asentados(4)
        self.assertEqual(mensajes(2), [["usuario", "Crea una ficha"], ["asistente", "Queda por aprobar."]])
        respuesta_ = asentados.nth(3)
        self.assertEqual(pasos(respuesta_), [["fichas.crear", "Por aprobar"]])
        self.assertEqual(conversacion.input_value(), str(c.pk))
        aprobar = respuesta_.locator("form.dm-asistente-aprobar")
        self.assertEqual(aprobar.count(), 1)
        # Aprobar quita el botón, corre la acción una vez y pega la respuesta que sigue.
        aprobar.locator("button[type=submit]").click()
        esperar_asentados(5)
        p.wait_for_function("() => !document.querySelector('[data-asistente-mensajes] form.dm-asistente-aprobar')")
        self.assertEqual(mensajes(4)[-1], ["asistente", "Hecho: creé la ficha."])
        error = p.locator("[data-asistente-error]")
        self.assertTrue(error.is_hidden(), error.text_content())
        self.assertTrue(p.evaluate("() => window.sinRecargar === true"), "el chat recargó la página")
        self.assertEqual(Ficha.objects.filter(titulo="Desde el chat", responsable=self.ana).count(), 1)
