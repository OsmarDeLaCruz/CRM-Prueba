"""automatizaciones.js y chatbot.js en Chromium con Playwright (DJANGOM_NAVEGADOR=1), 2026-11-01.

Sin proyecto de origen (incubación). Lo que cuidan: el formulario de reglas arma, mueve y quita pasos y condiciones sin
recargar, el refresco del servidor (cambiar cuenta o acción) conserva el orden y lo escrito, y lo guardado trae los pasos
en el orden en que quedaron en pantalla; la consola del bot pega la respuesta y la acción usada sin recargar, con el
modelo simulado. Las pruebas sin navegador de los mismos flujos (por POST) están en test_automatizaciones_e.py y _g.py.
"""

import re
from types import SimpleNamespace
from unittest import mock
from urllib.parse import urlencode

from django.contrib.auth.models import User
from django.test import override_settings

from djangom import acciones, permisos
from djangom.acciones import registro
from djangom.agente import cliente
from djangom.automatizaciones import motor
from djangom.automatizaciones.models import Bot, Conversacion, Regla
from djangom.conf import ajuste
from djangom.permisos import registro as registro_permisos
from djangom.pruebas.navegador import EnNavegador
from tests.app_prueba.models import Ficha, Linea
from tests.navegador_util import Retener
from tests.test_acciones import NOMBRES, _registrar_acciones
from tests.test_agente import CON_LLAVE, respuesta, texto, uso

AJUSTES = CON_LLAVE


# Lo que se lee del formulario de reglas (solo lectura).
_TIPOS = "() => [...document.querySelectorAll('[data-autom-pasos] > [data-autom-paso]')].map((p) => p.dataset.tipo)"
_NUMEROS = (
    "() => [...document.querySelectorAll('[data-autom-pasos] > [data-autom-paso]')]"
    ".map((p) => p.querySelector('[data-autom-numero]').textContent)"
)


def poner(localizador, valor):
    """Como la persona: elige en un select, escribe en lo demás."""
    if localizador.evaluate("(el) => el.tagName") == "SELECT":
        localizador.select_option(valor)
    else:
        localizador.fill(valor)


@override_settings(ROOT_URLCONF="tests.plataforma_urls", DJANGOM=AJUSTES)
class AutomatizacionesEnNavegador(EnNavegador):
    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(registro_permisos.restaurar, registro_permisos.copia())
        permisos.registrar_modulo("fichas", "Fichas")
        permisos.registrar_alcance(Ficha, permisos.solo_lo_mio("responsable"))
        permisos.registrar_rol("robot", "Robot", {"fichas": "editar"})
        permisos.registrar_rol("automatiza", "Automatiza", {"automatizaciones": "administrar", "fichas": "editar"})
        _registrar_acciones()
        for nombre in NOMBRES:
            cls.addClassCleanup(registro.quitar, nombre)
        en_linea = mock.patch.object(motor, "en_linea", lambda: bool(ajuste("AUTOMATIZACIONES_EN_LINEA", True)))
        en_linea.start()
        cls.addClassCleanup(en_linea.stop)
        super().setUpClass()

    def setUp(self):
        super().setUp()
        permisos.sincronizar()
        self.linea = Linea.objects.create(nombre="Mostrador")
        self.robot = acciones.crear_cuenta_de_servicio("robot", "robot")
        self.jefa = User.objects.create_user("jefa")
        permisos.asignar_rol(self.jefa, "automatiza")
        # 0.13.0: un bot sin alcance ya no actúa en el CRM; este recorrido necesita crear fichas.
        self.bot = Bot.objects.create(
            nombre="Recepción", cuenta=self.robot, activo=True, instrucciones="Sé breve.",
            alcance={"ver": ["*"], "mover": ["fichas.*"]},
        )  # fmt: skip
        # El servidor en vivo corre en otro hilo del mismo proceso: el parche del módulo le llega igual.
        self.api = mock.Mock()
        for parche in (mock.patch.object(cliente, "crear_cliente", return_value=SimpleNamespace(messages=self.api)),
                       mock.patch.object(cliente, "dormir")):  # fmt: skip
            parche.start()
            self.addCleanup(parche.stop)

    def test_formulario_de_regla_sin_recargar(self):
        ruta = "/automatizaciones/nueva/?" + urlencode({"linea": self.linea.pk})
        # 0.13.0: Ficha va con «solo lo mío» y el robot no ve lo mismo que jefa; esta regla la arma la administración.
        admin = User.objects.create_superuser("admin_reglas", password=None)
        p = self.abrir(ruta, admin)
        self.esperar_listo("form[data-autom-regla]", "automatizaciones/automatizaciones")
        pasos = p.locator("[data-autom-pasos] > [data-autom-paso]")

        def tipos():
            return p.evaluate(_TIPOS)

        def numeros():
            return p.evaluate(_NUMEROS)

        def foco_en(localizador) -> bool:
            return localizador.evaluate("(el) => el === document.activeElement || el.contains(document.activeElement)")

        def opcion(select, texto_):
            return select.evaluate(
                "(s, t) => [...s.options].find((o) => o.textContent.trim().startsWith(t)).value", texto_
            )

        def filas(lista):
            return lista.locator(":scope [data-autom-filas] > [data-autom-fila]")

        def llenar_fila(fila, campo, op, valor):
            fila.locator('[name$="-campo"]').fill(campo)
            poner(fila.locator('[name$="-op"]'), op)
            fila.locator('[name$="-valor"]').fill(valor)

        def agregar_paso(tipo):
            p.locator('[name="nuevo_tipo"]').select_option(tipo)
            p.locator("[data-autom-agregar]").click()
            return pasos.last

        def boton(paso, op):
            return paso.locator(f':scope [data-autom-op="{op}"]').first

        def refrescar(accion):
            """Lo que pide al servidor que repinte el formulario (`_op=refrescar`): una navegación."""
            with p.expect_navigation(wait_until="load"):
                accion()
            self.esperar_listo("form[data-autom-regla]", "automatizaciones/automatizaciones")

        # Con JS, los botones «sin JS» (refrescar) se esconden; la regla nace con un paso «accion».
        self.assertIn("dm-autom-js", p.locator("form[data-autom-regla]").get_attribute("class"))
        self.assertTrue(p.locator("[data-autom-sin-js]").first.is_hidden())
        self.assertEqual(tipos(), ["accion"])
        p.locator('[name="nombre"]').fill("Responder citas")
        # Cambiar la cuenta refresca desde el servidor y vuelve con el foco en el select y lo escrito.
        cuenta = p.locator("#dm-autom-cuenta")
        refrescar(lambda: cuenta.select_option(opcion(cuenta, "servicio-robot")))
        self.assertEqual(p.evaluate("() => document.activeElement && document.activeElement.id"), "dm-autom-cuenta")
        self.assertEqual(p.locator('[name="nombre"]').input_value(), "Responder citas")

        # El disparador «mensaje» muestra solo su parte; agregar filas al filtro enfoca la nueva y quitarlas las quita.
        p.locator("[data-autom-tipo]").select_option("mensaje")
        visibles = [d.get_attribute("data-disparador") for d in p.locator("[data-disparador]").all() if d.is_visible()]
        self.assertEqual(visibles, ["mensaje"])
        bot = p.locator("#dm-autom-disparador-bot")
        bot.select_option(opcion(bot, "Recepción"))
        filtro = p.locator('[data-autom-lista="filtro_mensaje"]')
        antes = filas(filtro).count()
        boton(filtro, "fila").click()
        boton(filtro, "fila").click()
        self.assertEqual(filas(filtro).count() - antes, 2)
        self.assertTrue(foco_en(filas(filtro).last), "el foco va a la fila nueva")
        while filas(filtro).count() > 1:
            filas(filtro).first.locator('[data-autom-op="quitar_fila"]').click()
        self.assertEqual(filas(filtro).count(), 1)
        llenar_fila(filas(filtro).first, "evento.salida.texto", "contiene", "cita")

        condiciones = p.locator('[data-autom-lista="condiciones"]')
        poner(p.locator('[name="condiciones-modo"]'), "alguna")
        llenar_fila(filas(condiciones).first, "evento.salida.origen", "=", "consola")
        boton(condiciones, "fila").click()
        llenar_fila(filas(condiciones).last, "evento.salida.borrar", "=", "x")
        filas(condiciones).last.locator('[data-autom-op="quitar_fila"]').click()
        self.assertEqual(filas(condiciones).count(), 1)

        # Quitar el único paso deja el foco en «Paso nuevo»; agregar enfoca el paso nuevo.
        boton(pasos.first, "quitar").click()
        self.assertEqual(pasos.count(), 0)
        self.assertEqual(p.evaluate("() => document.activeElement && document.activeElement.name"), "nuevo_tipo")
        notificar = agregar_paso("notificar")
        self.assertTrue(foco_en(notificar), "el foco va al paso nuevo")
        poner(notificar.locator('[name$="-rol"]'), "robot")
        notificar.locator('[name$="-titulo"]').fill("Cita pedida")
        notificar.locator('[name$="-texto"]').fill("{{evento.salida.texto}}")
        # Cambiar «Esperar» a «Hasta una fecha» cambia los campos que se ven.
        espera = agregar_paso("esperar")
        self.assertTrue(espera.locator('[name$="-dias"]').is_visible())
        espera.locator("[data-autom-esperar]").select_option("hasta")
        self.assertTrue(espera.locator('[name$="-hasta"]').is_visible())
        self.assertTrue(espera.locator('[name$="-dias"]').is_hidden())
        espera.locator('[name$="-hasta"]').fill("2026-11-05T10:00")
        # Una condición nueva dentro de un paso clonado lleva el prefijo de su lista.
        condicion = agregar_paso("condicion")
        lista_paso = condicion.locator("[data-autom-lista]").first
        boton(lista_paso, "fila").click()
        self.assertEqual(filas(lista_paso).count(), 2)
        prefijo = lista_paso.get_attribute("data-autom-lista")
        self.assertEqual(filas(lista_paso).last.locator('[name$="-fila"]').get_attribute("name"), prefijo + "-fila")
        llenar_fila(filas(lista_paso).first, "evento.salida.texto", "existe", "sí")
        filas(lista_paso).last.locator('[data-autom-op="quitar_fila"]').click()
        condicion.locator('[name$="-motivo"]').fill("Sin texto")
        # Un paso que se agrega y se quita no viaja; el foco vuelve al paso de antes.
        sobra = agregar_paso("webhook")
        boton(sobra, "quitar").click()
        self.assertTrue(condicion.evaluate("(el) => el === document.activeElement"))
        self.assertEqual(tipos(), ["notificar", "esperar", "condicion"])
        self.assertEqual(numeros(), ["1", "2", "3"])
        extremos = [
            boton(pasos.first, "subir").is_disabled(),
            boton(pasos.last, "bajar").is_disabled(),
            boton(pasos.first, "bajar").is_disabled(),
        ]
        self.assertEqual(extremos, [True, True, False])

        # Mover renumera y habilita o deshabilita subir y bajar; el foco se queda en el botón.
        bajar = boton(pasos.first, "bajar")
        manija = bajar.element_handle()
        bajar.click()
        self.assertTrue(manija.evaluate("(b) => b === document.activeElement"))
        boton(pasos.last, "subir").click()
        self.assertEqual(tipos(), ["esperar", "condicion", "notificar"])
        self.assertEqual(numeros(), ["1", "2", "3"])
        estados = [[boton(pasos.nth(i), "subir").is_disabled(), boton(pasos.nth(i), "bajar").is_disabled()]
                   for i in range(3)]  # fmt: skip
        self.assertEqual(estados, [[True, False], [False, False], [False, True]])

        # Elegir la acción refresca: el servidor conserva el orden de la pantalla y lo escrito.
        accion = agregar_paso("accion")
        refrescar(lambda: accion.locator("[data-autom-refrescar]").select_option("fichas.crear"))
        self.assertEqual(tipos(), ["esperar", "condicion", "notificar", "accion"])
        self.assertEqual(p.locator("[data-autom-esperar]").input_value(), "hasta")
        self.assertEqual(p.locator("[data-autom-tipo]").input_value(), "mensaje")
        accion = pasos.last
        self.assertTrue(foco_en(accion.locator("[data-autom-refrescar]")))
        accion.locator('[name$="-d-titulo"]').fill("Cita de {{evento.salida.texto}}")
        poner(accion.locator('[name$="-d-linea_id"]'), str(self.linea.pk))
        boton(accion, "subir").click()
        boton(pasos.nth(2), "subir").click()
        self.assertEqual(tipos(), ["esperar", "accion", "condicion", "notificar"])
        self.assertEqual(numeros(), ["1", "2", "3", "4"])
        with p.expect_navigation(url=re.compile(r"/automatizaciones/")):
            p.locator(".dm-autom-pie button[value=guardar]").click()

        regla = Regla.objects.get(nombre="Responder citas")
        detalle = acciones.ejecutar("automatizaciones.detalle", admin, {"id": regla.pk}).salida
        self.assertEqual(detalle["nombre"], "Responder citas")
        self.assertEqual(detalle["disparador"], {"tipo": "mensaje", "bot": self.bot.pk, "filtro": {"todas": [
            {"campo": "evento.salida.texto", "op": "contiene", "valor": "cita"}]}})  # fmt: skip
        self.assertEqual(detalle["condiciones"], {"alguna": [{"campo": "evento.salida.origen", "op": "=",
                                                              "valor": "consola"}]})  # fmt: skip
        self.assertEqual(detalle["pasos"], [
            {"tipo": "esperar", "hasta": "2026-11-05T10:00"},
            {"tipo": "accion", "accion": "fichas.crear",
             "datos": {"titulo": "Cita de {{evento.salida.texto}}", "linea_id": self.linea.pk}},
            {"tipo": "condicion", "todas": [{"campo": "evento.salida.texto", "op": "existe", "valor": True}],
             "motivo": "Sin texto"},
            {"tipo": "notificar", "usuarios": [], "rol": "robot", "titulo": "Cita pedida",
             "texto": "{{evento.salida.texto}}", "enlace": "", "correo": False},
        ])  # fmt: skip

    def test_consola_del_bot_sin_recargar(self):
        crear = uso("t1", "fichas__crear", {"titulo": "Cita del cliente", "linea_id": self.linea.pk})
        self.api.create.side_effect = [respuesta(crear, stop="tool_use"), respuesta(texto("Listo, quedó apartada.")),
                                       respuesta(texto("A las diez."))]  # fmt: skip
        p = self.abrir(f"/automatizaciones/bots/{self.bot.pk}/consola/", self.jefa)
        p.evaluate("() => { window.sinRecargar = true; }")  # se pierde si la página recarga
        lista = p.locator("[data-bot-mensajes]")
        form = p.locator("form[data-bot-enviar]")
        campo = form.locator("textarea[name=texto]")
        enviar = form.locator("button[type=submit]")
        asentados = lista.locator(":scope > .dm-bot-mensaje:not([data-pendiente])")

        def mensajes(desde=0):
            return asentados.evaluate_all(
                "(lis, d) => lis.slice(d).map((li) => [li.dataset.rol,"
                " ((li.querySelector('.dm-bot-texto') || {}).textContent || '').trim()])",
                desde,
            )

        def esperar_asentados(n):
            p.wait_for_function(
                "(n) => document.querySelectorAll('[data-bot-mensajes] > .dm-bot-mensaje:not([data-pendiente])')"
                ".length >= n",
                arg=n,
            )

        self.assertEqual(lista.locator("[data-bot-vacio]").count(), 1)
        # Mientras el servidor contesta: lo escrito y «Escribiendo…», con el botón deshabilitado.
        retener = Retener(p, r"/consola/")
        campo.fill("Quiero apartar una cita")
        enviar.click()
        self.assertTrue(retener.esperar(), "la consola no mandó el mensaje")
        provisional = lista.locator(":scope > [data-pendiente] .dm-bot-texto").all_text_contents()
        self.assertEqual(provisional, ["Quiero apartar una cita", "Escribiendo…"])
        self.assertTrue(enviar.is_disabled())
        retener.soltar()
        esperar_asentados(2)
        self.assertEqual(lista.locator("[data-bot-vacio]").count(), 0)
        self.assertEqual(mensajes(), [["cliente", "Quiero apartar una cita"], ["bot", "Listo, quedó apartada."]])
        acciones_ = asentados.last.locator(".dm-bot-pasos summary").evaluate_all(
            "(ss) => ss.map((s) => [s.querySelector('code').textContent, s.querySelector('.dm-chip').textContent])"
        )
        self.assertEqual(acciones_, [["fichas.crear", "Hecha"]])
        self.assertEqual(campo.input_value(), "")
        c = Conversacion.objects.get()
        conversacion = form.locator("[name=conversacion]")
        self.assertEqual(conversacion.input_value(), str(c.pk))
        self.assertEqual(p.evaluate("() => location.pathname"), f"/automatizaciones/bots/{self.bot.pk}/consola/{c.pk}/")
        self.assertTrue(enviar.is_enabled())
        # Enter manda el segundo a la misma conversación.
        campo.fill("¿A qué hora?")
        campo.press("Enter")
        esperar_asentados(4)
        self.assertEqual(mensajes(2), [["cliente", "¿A qué hora?"], ["bot", "A las diez."]])
        self.assertEqual(conversacion.input_value(), str(c.pk))
        self.assertTrue(p.evaluate("() => window.sinRecargar === true"), "la consola recargó la página")
        error = p.locator("[data-bot-error]")
        self.assertTrue(error.is_hidden(), error.text_content())
        self.assertTrue(Ficha.objects.filter(titulo="Cita del cliente", responsable=self.robot).exists())
        self.assertEqual(c.mensajes.count(), 4)
