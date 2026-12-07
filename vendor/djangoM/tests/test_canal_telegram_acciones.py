"""djangom.canal_telegram por acciones: paridad, contrato, `setWebhook`, `ping` y estado de los chats."""

import json

from django.test import SimpleTestCase, override_settings

from djangom import acciones
from djangom.acciones import paridad, registro
from djangom.acciones.models import Ejecucion, Evento, Resultado
from djangom.canal_telegram import servicios
from djangom.canal_telegram.models import EstadoChat, EstadoDeChat
from tests.telegram_base import AJUSTES, SECRETO, TOKEN, Base, error_api

CONTRATO = {
    "canal_telegram.chats": ("lee", "bandeja.ver"),
    "canal_telegram.configurar_webhook": ("configuracion", "bandeja.administrar"),
    "canal_telegram.ping": ("lee", "bandeja.administrar"),
}


class ParidadTests(SimpleTestCase):
    def test_todo_servicio_tiene_accion(self):
        self.assertEqual(paridad.huecos(servicios, {}), [])

    def test_contrato_del_catalogo(self):
        propias = {a.nombre: (a.efecto.value, a.permiso) for a in registro.todas() if a.nombre.startswith("canal_telegram.")}
        self.assertEqual(propias, CONTRATO)

    def test_las_que_salen_a_telegram_son_externas(self):
        por_nombre = registro.todas_por_nombre()
        self.assertTrue(por_nombre["canal_telegram.configurar_webhook"].externa)
        self.assertTrue(por_nombre["canal_telegram.ping"].externa)


class Acciones(Base):
    def correr(self, nombre, usuario, datos=None):
        return acciones.ejecutar(nombre, usuario, datos or {}, via="mcp")


class WebhookTests(Acciones):
    def test_configura_con_secreto_y_lista(self):
        hecho = self.correr("canal_telegram.configurar_webhook", self.jefe, {"id": self.tg.pk})
        self.assertEqual(self.api.metodos(), ["setWebhook"])
        cuerpo = self.api.json_de()
        self.assertEqual(cuerpo["url"], f"https://crm.ejemplo.mx/bandeja/webhook/{self.tg.clave}/")
        self.assertEqual(cuerpo["secret_token"], SECRETO)
        self.assertEqual(cuerpo["allowed_updates"], ["message", "edited_message", "my_chat_member"])
        self.assertFalse(cuerpo["drop_pending_updates"])
        self.assertEqual(hecho.salida["url"], cuerpo["url"])
        ejecucion = Ejecucion.objects.get(pk=hecho.ejecucion)
        self.assertEqual((ejecucion.via, ejecucion.resultado), ("mcp", Resultado.OK))
        self.assertTrue(Evento.objects.filter(nombre="canal_telegram.webhook_configurado").exists())

    def test_ni_secreto_ni_token_quedan_en_la_bitacora(self):
        hecho = self.correr("canal_telegram.configurar_webhook", self.jefe, {"id": self.tg.pk})
        ejecucion = Ejecucion.objects.get(pk=hecho.ejecucion)
        evento = Evento.objects.get(nombre="canal_telegram.webhook_configurado")
        texto = json.dumps([ejecucion.datos, ejecucion.salida, evento.datos], default=str)
        self.assertNotIn(SECRETO, texto)
        self.assertNotIn(TOKEN, texto)

    def test_url_base_de_la_entrada_y_soltar_pendientes(self):
        self.correr("canal_telegram.configurar_webhook", self.jefe,
                    {"id": self.tg.pk, "url_base": "https://otro.ejemplo:8443/", "soltar_pendientes": True})  # fmt: skip
        cuerpo = self.api.json_de()
        self.assertTrue(cuerpo["url"].startswith("https://otro.ejemplo:8443/bandeja/webhook/"))
        self.assertTrue(cuerpo["drop_pending_updates"])

    def test_url_que_telegram_no_acepta(self):
        for url in ("http://crm.ejemplo.mx", "https://crm.ejemplo.mx:9000", "https://crm.ejemplo.mx?a=1", "ftp://x"):
            with self.subTest(url=url), self.assertRaises(acciones.ReglaDeNegocio):
                self.correr("canal_telegram.configurar_webhook", self.jefe, {"id": self.tg.pk, "url_base": url})
        self.assertEqual(self.api.peticiones, [])

    def test_sin_url_base(self):
        ajustes = {k: v for k, v in AJUSTES.items() if k != "TELEGRAM_URL_BASE"}
        with override_settings(DJANGOM=ajustes), self.assertRaises(acciones.ReglaDeNegocio):
            self.correr("canal_telegram.configurar_webhook", self.jefe, {"id": self.tg.pk})

    def test_sin_secreto_no_se_configura(self):
        self.tg.credencial = "sin_secreto"
        self.tg.save()
        with self.assertRaises(acciones.ReglaDeNegocio):
            self.correr("canal_telegram.configurar_webhook", self.jefe, {"id": self.tg.pk})
        self.assertEqual(self.api.peticiones, [])

    def test_secreto_con_caracteres_que_telegram_rechaza(self):
        creds = {"tg": {"token": TOKEN, "secreto_webhook": "con espacio"}}
        with override_settings(DJANGOM={**AJUSTES, "BANDEJA_CREDENCIALES": creds}), self.assertRaises(acciones.ReglaDeNegocio):
            self.correr("canal_telegram.configurar_webhook", self.jefe, {"id": self.tg.pk})

    def test_otra_bandeja_no_es_de_telegram(self):
        with self.assertRaises(acciones.ReglaDeNegocio):
            self.correr("canal_telegram.configurar_webhook", self.jefe, {"id": self.bandeja.pk})

    def test_telegram_lo_rechaza(self):
        self.api.guion = [error_api(401, "Unauthorized")]
        with self.assertRaises(acciones.ReglaDeNegocio) as atrapado:
            self.correr("canal_telegram.configurar_webhook", self.jefe, {"id": self.tg.pk})
        self.assertNotIn(TOKEN, str(atrapado.exception))
        self.assertFalse(Evento.objects.filter(nombre="canal_telegram.webhook_configurado").exists())

    def test_un_agente_no_configura(self):
        with self.assertRaises(acciones.SinPermiso):
            self.correr("canal_telegram.configurar_webhook", self.ana, {"id": self.tg.pk})
        self.assertEqual(self.api.peticiones, [])


class PingTests(Acciones):
    def test_vivo(self):
        hecho = self.correr("canal_telegram.ping", self.jefe, {"id": self.tg.pk})
        self.assertEqual(hecho.salida, {"ok": True, "detalle": "@prueba_bot (42)"})
        self.assertEqual(self.api.metodos(), ["getMe"])

    def test_token_invalido_es_respuesta_no_error(self):
        self.api.guion = [error_api(401, "Unauthorized")]
        hecho = self.correr("canal_telegram.ping", self.jefe, {"id": self.tg.pk})
        self.assertEqual(hecho.salida, {"ok": False, "detalle": "Unauthorized"})

    def test_sin_token(self):
        self.tg.credencial = "sin_token"
        self.tg.save()
        hecho = self.correr("canal_telegram.ping", self.jefe, {"id": self.tg.pk})
        self.assertFalse(hecho.salida["ok"])

    def test_tambien_por_el_ping_de_la_bandeja(self):
        self.assertTrue(self.correr("bandeja.ping", self.jefe, {"id": self.tg.pk}).salida["ok"])

    def test_otra_bandeja_no_es_de_telegram(self):
        with self.assertRaises(acciones.ReglaDeNegocio):
            self.correr("canal_telegram.ping", self.jefe, {"id": self.bandeja.pk})

    def test_un_agente_no_hace_ping(self):
        with self.assertRaises(acciones.SinPermiso):
            self.correr("canal_telegram.ping", self.ana, {"id": self.tg.pk})


class ChatsTests(Acciones):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.mio = EstadoDeChat.objects.create(bandeja=cls.tg, chat_id="1", estado=EstadoChat.BLOQUEADO, motivo="x")
        cls.activo = EstadoDeChat.objects.create(bandeja=cls.tg, chat_id="2", estado=EstadoChat.ACTIVO)
        cls.ajeno = EstadoDeChat.objects.create(bandeja=cls.otro_tg, chat_id="3", estado=EstadoChat.BLOQUEADO)

    def ids(self, usuario, **datos):
        return {c["id"] for c in self.correr("canal_telegram.chats", usuario, datos).salida["chats"]}

    def test_solo_lo_de_sus_bandejas(self):
        self.assertEqual(self.ids(self.ana), {self.mio.pk, self.activo.pk})
        self.assertEqual(self.ids(self.jefe), {self.mio.pk, self.activo.pk, self.ajeno.pk})
        self.assertEqual(self.ids(self.ana, bandeja_id=self.otro_tg.pk), set())

    def test_filtros(self):
        self.assertEqual(self.ids(self.ana, estado="bloqueado"), {self.mio.pk})
        self.assertEqual(self.ids(self.ana, chat_id="2"), {self.activo.pk})

    def test_fila(self):
        salida = self.correr("canal_telegram.chats", self.lector, {"chat_id": "1"}).salida
        self.assertEqual(salida["total"], 1)
        fila = salida["chats"][0]
        self.assertEqual((fila["estado"], fila["se_le_puede_escribir"], fila["motivo"]), ("bloqueado", False, "x"))

    def test_sin_rol_no_lee(self):
        with self.assertRaises(acciones.SinPermiso):
            self.correr("canal_telegram.chats", self.sin_rol)
