"""Lo que una persona o un agente hace con un bot: poner su webhook y preguntar si está vivo."""

import re
from urllib.parse import urlsplit

from django.core.exceptions import ValidationError
from django.urls import NoReverseMatch, reverse

from djangom.auditoria import Evento, registrar
from djangom.bandeja import canales
from djangom.conf import ajuste

from . import canal

ORIGEN = "canal_telegram"
# Solo lo que se atiende. Sin lista, Telegram usa la del último setWebhook o manda de más.
ACTUALIZACIONES = ["message", "edited_message", "my_chat_member"]
PUERTOS = {None, 443, 80, 88, 8443}
_SECRETO_VALIDO = re.compile(r"[A-Za-z0-9_-]{1,256}")


def _exigir_telegram(bandeja) -> None:
    if bandeja.canal != canal.SLUG:
        raise ValidationError(f"«{bandeja.nombre}» no es una bandeja de Telegram.")


def _url_del_webhook(bandeja, url_base: str) -> str:
    base = (url_base or ajuste("TELEGRAM_URL_BASE", "") or "").rstrip("/")
    if not base:
        raise ValidationError({"url_base": 'Falta la URL pública del CRM (`url_base` o DJANGOM["TELEGRAM_URL_BASE"]).'})
    partes = urlsplit(base)
    try:
        puerto = partes.port
    except ValueError:
        puerto = -1
    if partes.scheme != "https" or not partes.hostname or partes.query or partes.fragment:
        raise ValidationError({"url_base": "Telegram solo manda el webhook a una URL https, sin parámetros."})
    if puerto not in PUERTOS:
        raise ValidationError({"url_base": "Telegram solo manda el webhook a los puertos 443, 80, 88 y 8443."})
    try:
        return base + reverse("djangom_bandeja:webhook", args=[bandeja.clave])
    except NoReverseMatch:
        raise ValidationError("Las rutas de djangom.bandeja no están montadas en este CRM.") from None


def configurar_webhook(usuario, bandeja, *, url_base: str = "", soltar_pendientes: bool = False) -> dict:
    """Le dice a Telegram adónde mandar, con el secreto de las credenciales. Sin secreto no se configura: el webhook lo
    rechazaría todo y Telegram lo seguiría intentando."""
    _exigir_telegram(bandeja)
    secreto = str(canales.credenciales_de(bandeja).get("secreto_webhook") or "")
    if not _SECRETO_VALIDO.fullmatch(secreto):
        raise ValidationError("`secreto_webhook` falta o no es válido: 1-256 caracteres de A-Z, a-z, 0-9, _ y -.")
    url = _url_del_webhook(bandeja, url_base)
    canal.cliente_de(bandeja).llamar("setWebhook", cuerpo={
        "url": url, "secret_token": secreto, "allowed_updates": ACTUALIZACIONES, "drop_pending_updates": soltar_pendientes,
    })  # fmt: skip
    registrar(bandeja, usuario, Evento.CAMPO, {"webhook": [None, url.partition("/webhook/")[0]]}, origen=ORIGEN)
    return {"url": url, "actualizaciones": ACTUALIZACIONES}


def ping(bandeja) -> canales.Salud:
    """`getMe`. Una falla es una respuesta, no un error."""
    _exigir_telegram(bandeja)
    return canales.de_bandeja(bandeja).ping(bandeja)
