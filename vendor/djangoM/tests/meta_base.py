"""Base de las pruebas de Meta. Ninguna llamada sale a la red: todo pasa por `DobleGraph`, un transporte de httpx que
responde según un guion y truena con lo no previsto. Los payloads de `fixtures/meta` tienen la forma de la documentación
oficial; los ids son los de sus ejemplos y las personas son inventadas."""

import hashlib
import hmac
import json
import tempfile
from pathlib import Path
from unittest import mock

import httpx
from cryptography.fernet import Fernet
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from djangom import permisos
from djangom.bandeja.models import Bandeja
from djangom.meta import tokens
from djangom.meta.models import CuentaMeta
from djangom.permisos import registro

User = get_user_model()
FIXTURES = Path(__file__).parent / "fixtures" / "meta"
SECRETO_APP = "secreto-de-la-app"
VERIFY = "palabra-de-paso"
TOKEN = "EAAJBtokendeprueba"
LLAVE = Fernet.generate_key().decode()
NUMERO = "106540352242922"
WABA = "102290129340398"
GRAPH = "https://graph.facebook.com/v26.0"


def fixture(nombre: str) -> dict:
    return json.loads((FIXTURES / f"{nombre}.json").read_text())


def firma(cuerpo: bytes, secreto: str = SECRETO_APP) -> str:
    return "sha256=" + hmac.new(secreto.encode(), cuerpo, hashlib.sha256).hexdigest()


def error_graph(status: int, codigo: int, mensaje: str = "error", **extra) -> httpx.Response:
    return httpx.Response(status, json={"error": {"message": mensaje, "code": codigo, "fbtrace_id": "T", **extra}})


class DobleGraph(httpx.MockTransport):
    """`al(metodo, ruta, respuesta...)` encola respuestas; la última se repite. `peticiones` guarda lo que llegó."""

    def __init__(self):
        self.guion: dict[tuple[str, str], list] = {}
        self.peticiones: list[httpx.Request] = []
        super().__init__(self._responder)

    def al(self, metodo: str, url: str, *respuestas) -> None:
        url = url if url.startswith("http") else f"{GRAPH}/{url}"
        self.guion[(metodo, url)] = list(respuestas)

    def _responder(self, peticion: httpx.Request) -> httpx.Response:
        self.peticiones.append(peticion)
        llave = (peticion.method, str(peticion.url.copy_with(query=None)))
        if llave not in self.guion:
            raise AssertionError(f"Llamada no prevista a Graph: {llave}")
        cola = self.guion[llave]
        paso = cola.pop(0) if len(cola) > 1 else cola[0]
        if isinstance(paso, BaseException):
            raise paso
        return paso

    def a(self, url: str) -> list[httpx.Request]:
        url = url if url.startswith("http") else f"{GRAPH}/{url}"
        return [p for p in self.peticiones if str(p.url.copy_with(query=None)) == url]


def ajustes(doble, **extra) -> dict:
    return {
        "META_APP_ID": "123456", "META_APP_SECRET": SECRETO_APP, "META_VERIFY_TOKEN": VERIFY,
        "META_LLAVES_TOKENS": [LLAVE], "META_GRAPH_TRANSPORTE": doble, "BANDEJA_EN_LINEA": True,
        "ADJUNTOS_MODELOS": ["djangom_bandeja.mensaje"], **extra,
    }  # fmt: skip


@override_settings(ROOT_URLCONF="tests.meta_urls", LOGIN_URL="/entrar/")
class BaseMeta(TestCase):
    """Prepara el doble y una bandeja de WhatsApp conectada, sin esperar de verdad entre reintentos."""

    AJUSTES_EXTRA: dict = {}

    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(registro.restaurar, registro.copia())
        permisos.registrar_rol("m_lector", "Lector", {"bandeja": "ver", "meta": "ver"})
        permisos.registrar_rol("m_agente", "Agente", {"bandeja": "editar", "contactos": "ver"})
        permisos.registrar_rol("m_jefe", "Jefe", {"bandeja": "administrar", "meta": "administrar", "contactos": "ver"})
        super().setUpClass()

    @classmethod
    def setUpTestData(cls):
        permisos.sincronizar()
        cls.jefe = cls.usuario("jefe", "m_jefe")
        cls.ana = cls.usuario("ana", "m_agente")
        cls.lector = cls.usuario("lector", "m_lector")
        cls.ajena = User.objects.create_user("ajena", password="x")
        permisos.asignar_rol(cls.ajena, "m_agente")
        cls.bandeja = Bandeja.objects.create(
            nombre="WhatsApp", canal="whatsapp", credencial="principal",
            config={"phone_number_id": NUMERO, "waba_id": WABA},
        )  # fmt: skip
        cls.bandeja.agentes.add(cls.ana, cls.lector)

    @staticmethod
    def usuario(nombre, rol):
        u = User.objects.create_user(nombre, password="x")
        permisos.asignar_rol(u, rol)
        return u

    def setUp(self):
        self.graph = DobleGraph()
        medios = tempfile.TemporaryDirectory()
        self.addCleanup(medios.cleanup)
        ajuste = override_settings(DJANGOM=ajustes(self.graph, **self.AJUSTES_EXTRA), MEDIA_ROOT=medios.name)
        ajuste.enable()
        self.addCleanup(ajuste.disable)
        dormir = mock.patch("djangom.meta.graph.dormir")
        self.dormir = dormir.start()
        self.addCleanup(dormir.stop)
        self.cuenta = CuentaMeta.objects.create(
            clave="principal", nombre="Principal", tipo="whatsapp", id_externo=WABA, token_cifrado=tokens.cifrar(TOKEN)
        )

    def postear(self, payload, *, firma_http=None, sin_firma=False):
        """Manda el webhook firmado, como Meta, y corre lo que queda para después de confirmar."""
        cuerpo = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
        cabeceras = {} if sin_firma else {"X-Hub-Signature-256": firma_http or firma(cuerpo)}
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(reverse("djangom_meta:webhook"), cuerpo, content_type="application/json",
                                    headers=cabeceras)  # fmt: skip
