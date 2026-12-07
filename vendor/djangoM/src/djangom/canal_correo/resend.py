"""Lo que se le pide a Resend: leer un correo recibido, bajar sus archivos y mandar. `requests` llega con Anymail.

Las URL de descarga son firmadas: a ellas nunca va la llave de API, y solo se aceptan por https y hacia hosts públicos,
también tras una redirección."""

import socket
from dataclasses import dataclass, field
from urllib.parse import quote, urljoin, urlsplit

import requests
from anymail.backends.resend import EmailBackend, ResendPayload
from anymail.inbound import AnymailInboundMessage
from django.core.exceptions import ValidationError

from djangom.automatizaciones.webhooks import ip_permitida
from djangom.conf import ajuste

from .cabeceras import limpiar

SALTOS_MAX = 5

# Interpretan el cuerpo: si se copiaran a un correo armado con los campos sueltos, lo descompondrían.
_CABECERAS_DE_ESTRUCTURA = {"from", "to", "cc", "bcc", "subject", "content-type", "content-transfer-encoding", "mime-version"}


class DemasiadoGrande(ValidationError):
    """Pasa del tope. Es `ValidationError` porque la bandeja lo deja como adjunto rechazado, sin reintentar."""


@dataclass(frozen=True)
class Leido:
    """Un correo recibido: `mensaje` para lo que sale del MIME; `datos`, lo que solo sabe el proveedor."""

    mensaje: AnymailInboundMessage
    datos: dict = field(default_factory=dict)


def _timeout() -> tuple[int, int]:
    return (5, int(ajuste("CORREO_TIMEOUT_SEG", 20)))


def url_api() -> str:
    url = ajuste("CORREO_RESEND_URL", "https://api.resend.com/")
    return url if url.endswith("/") else f"{url}/"


def _pedir(ruta: str, credenciales: dict) -> dict:
    respuesta = requests.get(
        urljoin(url_api(), ruta), headers={"Authorization": f"Bearer {credenciales['api_key']}"}, timeout=_timeout()
    )
    respuesta.raise_for_status()
    return respuesta.json()


def _revisar_destino(url: str) -> None:
    """https y host público; si una sola IP del host es interna se rechaza todo. Un DNS caído es OSError: se reintenta.

    shortcut: la conexión vuelve a resolver el host, así que un DNS que cambie entre la revisión y `requests` se colaría.
    Cerrarlo pide fijar la IP, como `automatizaciones.webhooks`, si estas URL dejan de venir solo de la API de Resend."""
    partes = urlsplit(url)
    if partes.scheme != "https" or not partes.hostname:
        raise ValueError("Resend devolvió una URL de descarga que no es https.")
    infos = socket.getaddrinfo(partes.hostname, partes.port or 443, type=socket.SOCK_STREAM)
    if not all(ip_permitida(info[4][0]) for info in infos):
        raise ValueError(f"La URL de descarga de Resend apunta a {partes.hostname}, que no es público.")


def _bajar(url: str, tope: int) -> bytes:
    for _ in range(SALTOS_MAX + 1):
        _revisar_destino(url)
        with requests.get(url, stream=True, timeout=_timeout(), allow_redirects=False) as respuesta:
            if respuesta.is_redirect:
                url = urljoin(url, respuesta.headers["location"])
                continue
            respuesta.raise_for_status()
            partes, total = [], 0
            for parte in respuesta.iter_content(1 << 16):
                total += len(parte)
                if total > tope:
                    raise DemasiadoGrande(f"El archivo pasa del límite de {tope} bytes.")
                partes.append(parte)
            return b"".join(partes)
    raise ValueError(f"La descarga de Resend pasó de {SALTOS_MAX} redirecciones.")


def _de_campos(datos: dict) -> AnymailInboundMessage:
    cabeceras = []
    for nombre, valor in (datos.get("headers") or {}).items():
        if nombre.lower() not in _CABECERAS_DE_ESTRUCTURA:
            cabeceras.extend((nombre, limpiar(v)) for v in (valor if isinstance(valor, list) else [valor]))
    if datos.get("message_id"):
        cabeceras.append(("Message-ID", limpiar(datos["message_id"])))
    originales = {k.lower(): v for k, v in (datos.get("headers") or {}).items()}
    return AnymailInboundMessage.construct(
        from_email=limpiar(originales.get("from") or datos.get("from")), to=limpiar(", ".join(datos.get("to") or [])) or None,
        subject=limpiar(datos.get("subject")), headers=cabeceras, text=datos.get("text"), html=datos.get("html"),
    )  # fmt: skip


def leer(email_id: str, credenciales: dict) -> Leido:
    """El MIME original es la fuente más completa, como en Anymail. Si no hay o pasa del tope, los campos ya interpretados
    por Resend bastan: los archivos se bajan aparte de todos modos."""
    datos = _pedir(f"emails/receiving/{quote(email_id, safe='')}", credenciales)
    url_crudo = (datos.get("raw") or {}).get("download_url")
    if url_crudo:
        try:
            crudo = _bajar(url_crudo, int(ajuste("CORREO_CRUDO_MAX_MB", 50)) * 1024 * 1024)
        except DemasiadoGrande:
            return Leido(_de_campos(datos), datos)
        return Leido(AnymailInboundMessage.parse_raw_mime_bytes(crudo), datos)
    return Leido(_de_campos(datos), datos)


def bajar_adjunto(email_id: str, adjunto_id: str, credenciales: dict, tope: int) -> bytes:
    ruta = f"emails/receiving/{quote(email_id, safe='')}/attachments/{quote(adjunto_id, safe='')}"
    return _bajar(_pedir(ruta, credenciales)["download_url"], tope)


def ping(credenciales: dict) -> None:
    _pedir("domains", credenciales)


class _Carga(ResendPayload):
    """Anymail no deja agregar cabeceras HTTP por mensaje, y `Idempotency-Key` va ahí, no en el correo."""

    def __init__(self, message, defaults, backend, *args, **kwargs):
        kwargs.setdefault("headers", {})["Idempotency-Key"] = message.clave_idempotencia
        super().__init__(message, defaults, backend, *args, **kwargs)


class Backend(EmailBackend):
    def build_message_payload(self, message, defaults):
        return _Carga(message, defaults, self)


def conexion(credenciales: dict) -> Backend:
    return Backend(api_key=credenciales["api_key"], api_url=url_api(), timeout=_timeout())
