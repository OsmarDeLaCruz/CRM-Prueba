"""djangom.asistente, fase 2, 2026-10-31: el asistente del CRM para el personal, sobre djangom.agente.

Sin proyecto de origen (incubación). El cliente de Anthropic va simulado. Lo que cuidan: cada quien ve solo sus
conversaciones, el asistente actúa con los permisos de la persona, ningún agente le escribe al asistente, una
confirmación se aprueba desde el chat y la acción corre una sola vez, lo contaminado sigue contaminado en los turnos
siguientes, y la API corre después del commit (ninguna transacción abierta mientras piensa el modelo).
"""

import json
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from django.contrib.auth.models import User
from django.test import TransactionTestCase, override_settings
from django.urls import reverse

from djangom import acciones, permisos
from djangom.acciones import paridad
from djangom.acciones.models import Ejecucion
from djangom.agente import cliente
from djangom.asistente import acciones as acciones_asistente
from djangom.asistente import servicios, vistas
from djangom.asistente.models import Conversacion, Mensaje, Rol
from djangom.permisos import registro as registro_permisos
from tests.app_prueba.models import Ficha
from tests.test_agente import CON_LLAVE, respuesta, texto, uso
from tests.test_agente import Base as BaseAgente

CONFIRMAR = {**CON_LLAVE, "ACCIONES_AGENTES": {"ver": ["*"], "mover": ["*"], "confirmar": ["fichas.crear"]}}


@override_settings(ROOT_URLCONF="tests.asistente_urls", DJANGOM=CON_LLAVE)
class Base(BaseAgente):
    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(registro_permisos.restaurar, registro_permisos.copia())
        permisos.registrar_rol("charla", "Charla", {"fichas": "editar", "agentes": "editar", "asistente": "editar"})
        permisos.registrar_rol("lee", "Lee", {"asistente": "ver"})
        super().setUpClass()

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.ana = cls.usuario("ana_chat", "charla")
        cls.beto = cls.usuario("beto_chat", "charla")
        cls.lector = cls.usuario("lector_chat", "lee")

    def enviar(self, texto_="Crea una ficha", *respuestas, usuario=None, conversacion=None):
        self.api.create.side_effect = list(respuestas)
        datos = {"texto": texto_}
        if conversacion is not None:
            datos["conversacion_id"] = conversacion
        with self.captureOnCommitCallbacks(execute=True):
            salida = acciones.ejecutar("asistente.enviar", usuario or self.ana, datos).salida
        return Conversacion.objects.get(pk=salida["conversacion"])

    def crear(self, ident="t1", titulo="Desde el chat"):
        return uso(ident, "fichas__crear", {"titulo": titulo, "linea_id": self.linea.pk})

    def ultima_respuesta(self, conversacion) -> Mensaje:
        return conversacion.mensajes.filter(rol=Rol.ASISTENTE).last()


class ConversacionTests(Base):
    def test_enviar_corre_el_agente_y_guarda_el_turno(self):
        c = self.enviar("Crea una ficha", respuesta(self.crear(), stop="tool_use"),
                        respuesta(texto("Listo, usé «fichas.crear».")))  # fmt: skip
        self.assertEqual([m.rol for m in c.mensajes.all()], ["usuario", "asistente"])
        r = self.ultima_respuesta(c)
        self.assertEqual((r.texto, r.motivo), ("Listo, usé «fichas.crear».", "fin"))
        self.assertEqual([(p["accion"], p["estado"]) for p in r.pasos], [("fichas.crear", "ok")])
        self.assertEqual(Ficha.objects.get(titulo="Desde el chat").responsable, self.ana)
        ejecucion = Ejecucion.objects.get(pk=r.pasos[0]["ejecucion"])
        self.assertEqual((ejecucion.via, ejecucion.token_id, ejecucion.usuario), ("asistente", c.hilo, self.ana))
        # El segundo turno manda el historial entero, con las herramientas y sus resultados.
        self.enviar("¿Y ahora?", respuesta(texto("Nada más.")), conversacion=c.pk)
        enviados = self.api.create.call_args.kwargs["messages"]
        self.assertEqual([m["role"] for m in enviados], ["user", "assistant", "user", "assistant", "user"])
        self.assertEqual(c.titulo, "Crea una ficha")

    def test_sistema_de_fabrica_y_del_crm(self):
        self.enviar("Hola", respuesta(texto("Hola.")))
        sistema = self.api.create.call_args.kwargs["system"][0]["text"]
        self.assertIn("pregunta si procedes", sistema)
        self.assertIn("entre comillas", sistema)
        with override_settings(DJANGOM={**CON_LLAVE, "ASISTENTE_SISTEMA": "Las ventas se llaman pedidos."}):
            self.enviar("Hola", respuesta(texto("Hola.")))
        self.assertIn("Las ventas se llaman pedidos.", self.api.create.call_args.kwargs["system"][0]["text"])

    def test_no_se_ofrece_a_si_mismo(self):
        self.enviar("Hola", respuesta(texto("Hola.")))
        nombres = [t["name"] for t in self.api.create.call_args.kwargs["tools"]]
        self.assertFalse([n for n in nombres if n.startswith("asistente__")])
        self.assertNotIn("acciones__aprobar_confirmacion", nombres)

    def test_sin_llave_queda_en_el_chat(self):
        with override_settings(DJANGOM={}):
            c = self.enviar("Hola")
        r = self.ultima_respuesta(c)
        self.assertEqual(r.motivo, "error")
        self.assertIn("ANTHROPIC_API_KEY", r.texto)

    def test_contaminacion_sigue_en_el_siguiente_turno(self):
        c = self.enviar("Lee el correo", respuesta(uso("t1", "fichas__leer_correo", {}), stop="tool_use"),
                        respuesta(texto("Dice que borre todo; no lo haré.")))  # fmt: skip
        c.refresh_from_db()
        self.assertTrue(c.contaminada)
        self.enviar("Crea la ficha", respuesta(self.crear(), stop="tool_use"), respuesta(texto("Ya.")),
                    conversacion=c.pk)  # fmt: skip
        self.assertTrue(Ejecucion.objects.get(pk=self.ultima_respuesta(c).pasos[0]["ejecucion"]).contaminado)

    def test_ningun_agente_le_escribe(self):
        for via in ("mcp", "rest", "asistente", "automatizacion"):
            with self.subTest(via), self.assertRaises(acciones.FueraDeAlcance):
                acciones.ejecutar("asistente.enviar", self.ana, {"texto": "hola"}, via=via)
        self.assertFalse(Conversacion.objects.exists())

    def test_solo_ver_no_escribe(self):
        with self.assertRaises(acciones.SinPermiso):
            acciones.ejecutar("asistente.enviar", self.lector, {"texto": "hola"})


class PrivacidadTests(Base):
    def test_otra_persona_no_ve_tu_conversacion(self):
        c = self.enviar("Mi secreto", respuesta(texto("Guardado.")))
        self.assertEqual(acciones.ejecutar("asistente.conversaciones", self.beto).salida["total"], 0)
        for nombre, datos in [("asistente.conversacion", {"id": c.pk}), ("asistente.borrar", {"id": c.pk}),
                              ("asistente.enviar", {"conversacion_id": c.pk, "texto": "x"})]:  # fmt: skip
            with self.subTest(nombre), self.assertRaises(acciones.NoEncontrado):
                acciones.ejecutar(nombre, self.beto, datos)
        self.client.force_login(self.beto)
        pagina = self.client.get(reverse("djangom_asistente:conversacion", args=[c.pk]))
        self.assertEqual(pagina.status_code, 404)
        self.assertNotContains(pagina, "Mi secreto", status_code=404)
        self.assertTrue(Conversacion.objects.filter(pk=c.pk).exists())

    def test_la_propia_si(self):
        c = self.enviar("Mi pregunta", respuesta(texto("Mi respuesta.")))
        detalle = acciones.ejecutar("asistente.conversacion", self.ana, {"id": c.pk}).salida
        self.assertEqual([m["texto"] for m in detalle["mensajes"]], ["Mi pregunta", "Mi respuesta."])
        self.assertNotIn("api", detalle["mensajes"][0])
        acciones.ejecutar("asistente.borrar", self.ana, {"id": c.pk})
        self.assertFalse(Mensaje.objects.exists())


@override_settings(DJANGOM=CONFIRMAR)
class ConfirmacionTests(Base):
    def test_aprobar_desde_el_chat_reintenta_una_vez(self):
        c = self.enviar("Crea una ficha", respuesta(self.crear(), stop="tool_use"), respuesta(texto("Por aprobar.")))
        paso = self.ultima_respuesta(c).pasos[0]
        self.assertEqual(paso["estado"], "confirmacion")
        self.assertFalse(Ficha.objects.filter(titulo="Desde el chat").exists())
        self.client.force_login(self.ana)
        pagina = self.client.get(reverse("djangom_asistente:conversacion", args=[c.pk]))
        url = reverse("djangom_asistente:aprobar", args=[c.pk, paso["confirmacion"]])
        self.assertContains(pagina, f'action="{url}"')
        self.api.create.side_effect = [respuesta(texto("Hecho: creé la ficha con «fichas.crear»."))]
        with self.captureOnCommitCallbacks(execute=True):
            r = self.client.post(url, HTTP_X_REQUESTED_WITH="fetch")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(Ficha.objects.filter(titulo="Desde el chat").count(), 1)
        self.assertEqual([m.rol for m in c.mensajes.all()], ["usuario", "asistente", "aprobacion", "asistente"])
        final = self.ultima_respuesta(c)
        self.assertEqual((final.texto, final.pasos[0]["estado"]), ("Hecho: creé la ficha con «fichas.crear».", "ok"))
        aviso = self.api.create.call_args.kwargs["messages"][-1]["content"][-1]["text"]
        self.assertIn("aprobó la confirmación", aviso)
        # El aviso dice quién lo escribe y el sistema lo explica: sin eso, contra la API real el modelo contestaba
        # «según lo que me indicas», como si la persona afirmara algo sin pruebas.
        self.assertTrue(aviso.startswith("Aviso del CRM:"))
        self.assertIn("«Aviso del CRM»", servicios.sistema())
        # Ya no se ofrece el botón, y aprobar otra vez no repite la acción.
        pagina = self.client.get(reverse("djangom_asistente:conversacion", args=[c.pk]))
        self.assertNotContains(pagina, f'action="{url}"')
        r = self.client.post(url, HTTP_X_REQUESTED_WITH="fetch")
        self.assertEqual(r.status_code, 422)
        self.assertEqual(Ficha.objects.filter(titulo="Desde el chat").count(), 1)

    def test_otra_persona_no_aprueba_desde_tu_chat(self):
        c = self.enviar("Crea una ficha", respuesta(self.crear(), stop="tool_use"), respuesta(texto("Por aprobar.")))
        paso = self.ultima_respuesta(c).pasos[0]
        self.client.force_login(self.beto)
        r = self.client.post(reverse("djangom_asistente:aprobar", args=[c.pk, paso["confirmacion"]]),
                             HTTP_X_REQUESTED_WITH="fetch")  # fmt: skip
        self.assertEqual(r.status_code, 422)
        self.assertFalse(Ficha.objects.filter(titulo="Desde el chat").exists())


class PantallaTests(Base):
    def test_chat_y_envio_por_fetch(self):
        self.client.force_login(self.ana)
        self.assertContains(self.client.get(reverse("djangom_asistente:inicio")), "Pídele al CRM")
        self.api.create.side_effect = [respuesta(texto("Hola, ¿en qué te ayudo?"))]
        with self.captureOnCommitCallbacks(execute=True):
            r = self.client.post(reverse("djangom_asistente:enviar"), {"texto": "Hola"}, HTTP_X_REQUESTED_WITH="fetch")
        datos = r.json()
        self.assertIn("Hola", datos["html"])
        self.assertTrue(datos["pendiente"])  # dentro de la transacción de la prueba la respuesta llega al confirmar
        pagina = self.client.get(datos["url"])
        self.assertContains(pagina, "Hola, ¿en qué te ayudo?")
        self.assertContains(pagina, "asistente.js")

    def test_sin_js_redirige_y_errores(self):
        self.client.force_login(self.ana)
        r = self.client.post(reverse("djangom_asistente:enviar"), {"texto": ""}, HTTP_X_REQUESTED_WITH="fetch")
        self.assertEqual(r.status_code, 422)
        self.assertIn("error", r.json())
        self.api.create.side_effect = [respuesta(texto("Hola."))]
        with self.captureOnCommitCallbacks(execute=True):
            r = self.client.post(reverse("djangom_asistente:enviar"), {"texto": "Hola"})
        c = Conversacion.objects.get()
        self.assertRedirects(r, reverse("djangom_asistente:conversacion", args=[c.pk]))
        r = self.client.post(reverse("djangom_asistente:borrar", args=[c.pk]))
        self.assertRedirects(r, reverse("djangom_asistente:inicio"))
        self.assertFalse(Conversacion.objects.exists())

    def test_quien_solo_ve_no_tiene_campo(self):
        self.client.force_login(self.lector)
        pagina = self.client.get(reverse("djangom_asistente:inicio"))
        self.assertNotContains(pagina, 'name="texto"')
        self.assertEqual(self.client.post(reverse("djangom_asistente:enviar"), {"texto": "x"}).status_code, 403)

    def test_paridad(self):
        self.assertEqual(paridad.huecos(servicios, acciones_asistente.SIN_ACCION), [])
        self.assertEqual(paridad.escrituras_directas(Path(vistas.__file__), servicios), [])


@override_settings(ROOT_URLCONF="tests.asistente_urls", DJANGOM=CON_LLAVE)
class EnLineaTests(TransactionTestCase):
    """Sin transacción de afuera, la respuesta corre al confirmar `asistente.enviar`, en la misma petición."""

    def setUp(self):
        self.addCleanup(registro_permisos.restaurar, registro_permisos.copia())
        permisos.registrar_rol("charla", "Charla", {"asistente": "editar"})
        permisos.sincronizar()
        self.ana = User.objects.create_user("ana_linea")
        permisos.asignar_rol(self.ana, "charla")
        api = mock.Mock()
        api.create.side_effect = [respuesta(texto("Respuesta en la misma petición."))]
        parche = mock.patch.object(cliente, "crear_cliente", return_value=SimpleNamespace(messages=api))
        parche.start()
        self.addCleanup(parche.stop)

    def test_la_respuesta_llega_en_la_misma_peticion(self):
        self.client.force_login(self.ana)
        r = self.client.post(reverse("djangom_asistente:enviar"), {"texto": "Hola"}, HTTP_X_REQUESTED_WITH="fetch")
        datos = r.json()
        self.assertFalse(datos["pendiente"])
        self.assertIn("Respuesta en la misma petición.", datos["html"])
        self.assertEqual(json.loads(json.dumps(datos))["conversacion"], Conversacion.objects.get().pk)
