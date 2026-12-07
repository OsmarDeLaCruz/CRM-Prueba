"""Base de las pruebas de djangom.canal_telegram: un doble de la Bot API sobre `httpx.MockTransport`, sin red, y updates
con la forma documentada en https://core.telegram.org/bots/api (Bot API 10.3, consultada el 2026-11-04). El cliente y el
transporte que pone el token son los de verdad: el doble recibe lo que recibiría Telegram."""

import json
from unittest import mock

import httpx
from django.test import override_settings
from django.urls import reverse

from djangom.bandeja.models import Bandeja, Conversacion, IdentidadDeCanal
from tests import bandeja_base

TOKEN = "123456789:AAFakeTokenFakeTokenFakeTokenFake_01"
SECRETO = "secreto_de-prueba"
CHAT = 555001
FECHA = 1790000000
AJUSTES = {
    **bandeja_base.AJUSTES,
    "BANDEJA_CREDENCIALES": {
        **bandeja_base.AJUSTES["BANDEJA_CREDENCIALES"],
        "tg": {"token": TOKEN, "secreto_webhook": SECRETO},
        "sin_secreto": {"token": TOKEN},
        "sin_token": {"secreto_webhook": SECRETO},
    },
    "TELEGRAM_URL_BASE": "https://crm.ejemplo.mx",
}
PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32
PDF = b"%PDF-1.4\n" + b"x" * 32
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 32


def error_api(codigo: int, descripcion: str, **parametros) -> httpx.Response:
    cuerpo = {"ok": False, "error_code": codigo, "description": descripcion}
    if parametros:
        cuerpo["parameters"] = parametros
    return httpx.Response(codigo, json=cuerpo)


class ApiDoble:
    """`guion`: lo que responde el siguiente método (un httpx.Response, o una excepción para fallar la red). Sin guion,
    responde como Telegram. `archivos`: el `file_path` que sirve cada `file_id`, con sus bytes."""

    def __init__(self):
        self.peticiones: list[httpx.Request] = []
        self.guion: list = []
        self.archivos: dict[str, tuple[str, bytes]] = {}
        self._siguiente = 900

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.peticiones.append(request)
        if self.guion:
            paso = self.guion.pop(0)
            if isinstance(paso, Exception):
                raise paso
            if callable(paso):
                raise paso(request)
            return paso
        if request.url.path.startswith("/file/"):
            ruta = request.url.path.split("/", 3)[3]
            contenido = {r: b for r, b in self.archivos.values()}.get(ruta)
            return httpx.Response(200, content=contenido) if contenido is not None else httpx.Response(404)
        metodo = request.url.path.rsplit("/", 1)[-1]
        if metodo == "getMe":
            return httpx.Response(200, json={"ok": True, "result": {"id": 42, "is_bot": True, "first_name": "Bot",
                                                                    "username": "prueba_bot"}})  # fmt: skip
        if metodo == "getFile":
            file_id = json.loads(request.content)["file_id"]
            ruta = self.archivos[file_id][0]
            return httpx.Response(200, json={"ok": True, "result": {"file_id": file_id, "file_unique_id": "u", "file_path": ruta}})
        if metodo == "setWebhook":
            return httpx.Response(200, json={"ok": True, "result": True, "description": "Webhook was set"})
        self._siguiente += 1
        return httpx.Response(200, json={"ok": True, "result": {"message_id": self._siguiente, "date": FECHA,
                                                                "chat": {"id": CHAT, "type": "private"}}})  # fmt: skip

    def metodos(self) -> list[str]:
        return [p.url.path.rsplit("/", 1)[-1] for p in self.peticiones]

    def json_de(self, indice: int = -1) -> dict:
        return json.loads(self.peticiones[indice].content)


def de(chat=CHAT) -> dict:
    return {"id": chat, "is_bot": False, "first_name": "Ana", "last_name": "Ruiz", "username": "anaruiz", "language_code": "es"}


def privado(chat=CHAT) -> dict:
    return {"id": chat, "first_name": "Ana", "last_name": "Ruiz", "username": "anaruiz", "type": "private"}


def mensaje(mid=10, chat=CHAT, fecha=FECHA, **campos) -> dict:
    return {"message_id": mid, "from": de(chat), "chat": privado(chat), "date": fecha, **campos}


def miembro(status: str, fecha=FECHA, chat=CHAT, tipo_chat="private") -> dict:
    chat_obj = privado(chat) if tipo_chat == "private" else {"id": chat, "title": "Equipo", "type": tipo_chat}
    return {
        "chat": chat_obj, "from": de(chat), "date": fecha,
        "old_chat_member": {"user": {"id": 42, "is_bot": True, "first_name": "Bot"}, "status": "member"},
        "new_chat_member": {"user": {"id": 42, "is_bot": True, "first_name": "Bot"}, "status": status},
    }  # fmt: skip


def archivo(file_id="F1", **campos) -> dict:
    return {"file_id": file_id, "file_unique_id": f"u{file_id}", **campos}


@override_settings(DJANGOM=AJUSTES)
class Base(bandeja_base.Base):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.tg = Bandeja.objects.create(nombre="Bot", canal="telegram", credencial="tg")
        cls.tg.agentes.add(cls.ana, cls.lector)
        cls.otro_tg = Bandeja.objects.create(nombre="Otro bot", canal="telegram", credencial="tg")
        cls.otro_tg.agentes.add(cls.beto)

    def setUp(self):
        super().setUp()
        self.api = ApiDoble()
        self._update = 7000
        parche = mock.patch("djangom.canal_telegram.cliente._red", lambda: httpx.MockTransport(self.api))
        parche.start()
        self.addCleanup(parche.stop)

    def update(self, campo: str = "message", valor=None, update_id=None) -> dict:
        self._update += 1
        return {"update_id": update_id if update_id is not None else self._update, campo: valor if valor is not None else mensaje()}

    def webhook(self, update, secreto=SECRETO, bandeja=None):
        cuerpo = update if isinstance(update, bytes) else json.dumps(update).encode()
        cabeceras = {} if secreto is None else {"X-Telegram-Bot-Api-Secret-Token": secreto}
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(reverse("djangom_bandeja:webhook", args=[(bandeja or self.tg).clave]), cuerpo,
                                    content_type="application/json", headers=cabeceras)  # fmt: skip

    def conversacion_tg(self, chat=CHAT, bandeja=None) -> Conversacion:
        bandeja = bandeja or self.tg
        identidad, _ = IdentidadDeCanal.objects.get_or_create(bandeja=bandeja, id_externo=str(chat))
        return Conversacion.objects.get_or_create(identidad=identidad, hilo_externo="", defaults={"bandeja": bandeja})[0]
