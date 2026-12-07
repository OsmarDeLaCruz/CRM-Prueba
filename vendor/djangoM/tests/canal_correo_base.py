"""Base de las pruebas de djangom.canal_correo: un Resend doble a nivel de `requests`, para que corran de verdad la firma de
Svix, el parseo de Anymail y el JSON que arma su backend. Los payloads siguen la forma documentada por Resend (consultada
el 2026-11-04); ninguna prueba toca la red."""

import base64
import ipaddress
import json
import socket
import time
import uuid
from email import message_from_bytes
from email.message import EmailMessage
from unittest import mock
from urllib.parse import urljoin

import requests
from django.test import override_settings
from django.urls import reverse
from svix.webhooks import Webhook

from djangom.bandeja.models import Bandeja, Mensaje
from tests.bandeja_base import AJUSTES, Base

SECRETO = "whsec_" + base64.b64encode(b"secreto-de-prueba-para-svix-1234").decode()
PROPIA = "ventas@correo.ejemplo.test"
AJUSTES_CORREO = {
    **AJUSTES,
    "BANDEJA_CREDENCIALES": {
        **AJUSTES["BANDEJA_CREDENCIALES"],
        "correo": {"api_key": "re_prueba", "secreto_webhook": SECRETO},
    },
}


def respuesta(cuerpo=b"", estado=200, cabeceras=None) -> requests.Response:
    r = requests.Response()
    r.status_code = estado
    r._content = json.dumps(cuerpo).encode() if isinstance(cuerpo, dict | list) else cuerpo
    r._content_consumed = True
    r.headers.update(cabeceras or {})
    r.encoding = "utf-8"
    return r


def mime(de="Ana <ana@cliente.test>", para=PROPIA, asunto="Consulta", texto="Hola", html=None, message_id=None,
         cabeceras=None) -> bytes:  # fmt: skip
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = de, para, asunto
    m["Message-ID"] = message_id or f"<{uuid.uuid4()}@cliente.test>"
    for nombre, valor in (cabeceras or {}).items():
        m[nombre] = valor
    if texto is not None:
        m.set_content(texto)
    if html is not None:
        if texto is None:
            m.set_content(html, subtype="html")
        else:
            m.add_alternative(html, subtype="html")
    return m.as_bytes()


class ResendDoble:
    """Lo que Resend devolvería. `get` y `request` reemplazan a los de `requests`; `enviados` guarda cada POST a /emails."""

    def __init__(self):
        self.correos, self.descargas, self.adjuntos = {}, {}, {}
        self.enviados, self.guion_envio = [], []
        self.pedidos = []
        self.ips = {}

    def resolver(self, host, puerto, *args, **kwargs):
        """Todo host es público salvo el que la prueba ponga en `ips`; una IP escrita en la URL se resuelve a sí misma."""
        try:
            ip = str(ipaddress.ip_address(host))
        except ValueError:
            ip = self.ips.get(host, "93.184.216.34")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, puerto))]

    def get(self, url, headers=None, stream=False, timeout=None, allow_redirects=True):
        self.pedidos.append({"url": url, "headers": headers or {}, "timeout": timeout})
        if timeout is None:
            raise AssertionError(f"Petición sin timeout: {url}")
        if url in self.descargas:
            contenido = self.descargas[url]
            contenido = contenido if isinstance(contenido, requests.Response) else respuesta(contenido)
            # Como `requests`: con allow_redirects sigue el salto sin que el llamador vea nada.
            if allow_redirects and contenido.is_redirect:
                return self.get(urljoin(url, contenido.headers["location"]), headers, stream, timeout)
            return contenido
        ruta = url.partition("/emails/receiving/")[2]
        if "/attachments/" in ruta:
            return respuesta(self.adjuntos[ruta])
        if ruta in self.correos:
            return respuesta(self.correos[ruta])
        return respuesta({"message": "no existe"}, 404)

    def request(self, method=None, url=None, data=None, headers=None, **kwargs):
        cuerpo = json.loads(data)
        self.enviados.append({"url": url, "datos": cuerpo, "headers": headers or {}, "timeout": kwargs.get("timeout")})
        if self.guion_envio:
            return self.guion_envio.pop(0)
        return respuesta({"id": f"re-{len(self.enviados)}"})


@override_settings(ROOT_URLCONF="tests.bandeja_urls", LOGIN_URL="/entrar/", DJANGOM=AJUSTES_CORREO)
class BaseCorreo(Base):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.correo = Bandeja.objects.create(nombre="Ventas", canal="correo", credencial="correo",
                                            config={"direccion": PROPIA, "nombre_remitente": "Ventas"})  # fmt: skip
        cls.correo.agentes.add(cls.ana, cls.lector)
        cls.ajena = Bandeja.objects.create(nombre="Ajena", canal="correo", credencial="correo",
                                           config={"direccion": "otra@correo.ejemplo.test"})  # fmt: skip

    def setUp(self):
        super().setUp()
        self.resend = ResendDoble()
        for parche in (mock.patch("requests.get", self.resend.get),
                       mock.patch("socket.getaddrinfo", self.resend.resolver),
                       mock.patch("requests.Session.request", side_effect=self.resend.request)):  # fmt: skip
            parche.start()
            self.addCleanup(parche.stop)
        self._folio = 0

    def firmar(self, cuerpo: bytes, svix_id: str, momento: float | None = None, secreto: str = SECRETO) -> dict:
        marca = momento if momento is not None else time.time()
        from datetime import UTC, datetime

        firma = Webhook(secreto).sign(svix_id, datetime.fromtimestamp(marca, tz=UTC), cuerpo.decode())
        return {"svix-id": svix_id, "svix-timestamp": str(int(marca)), "svix-signature": firma}

    def webhook(self, payload: dict, *, svix_id=None, bandeja=None, cabeceras=None):
        """Manda el webhook firmado y corre lo que queda para después de confirmar."""
        bandeja = bandeja or self.correo
        cuerpo = json.dumps(payload).encode()
        with self.captureOnCommitCallbacks(execute=True):
            return self.client.post(
                reverse("djangom_bandeja:webhook", args=[bandeja.clave]), cuerpo, content_type="application/json",
                headers=cabeceras if cabeceras is not None else self.firmar(cuerpo, svix_id or f"msg_{uuid.uuid4()}"),
            )  # fmt: skip

    def recibir(self, crudo: bytes | None = None, *, datos=None, para=PROPIA, svix_id=None, bandeja=None, sin_from=False, **de_mime):
        """Un correo recibido de punta a punta: el webhook de metadatos y la lectura por la API. Devuelve su `email_id`."""
        self._folio += 1
        email_id = f"recibido-{self._folio}"
        crudo = crudo if crudo is not None else mime(**de_mime)
        url = f"https://cdn.resend.test/crudo/{email_id}"
        self.resend.descargas[url] = crudo
        # Autenticado salvo que la prueba diga otra cosa: lo que no pasa va a revisión, y aquí se prueba lo demás.
        self.resend.correos[email_id] = {"id": email_id, "raw": {"download_url": url}, "attachments": [],
                                         "from": message_from_bytes(crudo)["From"],
                                         "authentication": {"spf": "pass", "dkim": "pass", "dmarc": "pass"}, **(datos or {})}  # fmt: skip
        if sin_from:
            del self.resend.correos[email_id]["from"]
        payload = {"type": "email.received", "created_at": "2026-11-04T10:00:00.000Z", "data": {
            "email_id": email_id, "created_at": "2026-11-04T10:00:00.000Z", "from": "x@y.test", "to": [para], "cc": [],
            "bcc": [], "received_for": [], "subject": "x",
        }}  # fmt: skip
        self.assertEqual(self.webhook(payload, svix_id=svix_id, bandeja=bandeja).status_code, 200)
        return email_id

    def acuse(self, tipo: str, email_id: str, *, svix_id=None, **campos):
        return self.webhook({"type": tipo, "created_at": "2026-11-04T10:00:00.000Z", "data": {
            "email_id": email_id, "from": f"Ventas <{PROPIA}>", "to": ["ana@cliente.test"], "subject": "x", **campos,
        }}, svix_id=svix_id)  # fmt: skip

    def ultimo(self) -> Mensaje:
        return Mensaje.objects.filter(bandeja=self.correo).order_by("-pk").first()
