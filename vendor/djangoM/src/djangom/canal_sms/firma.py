"""Firma `X-Twilio-Signature`: base64(HMAC-SHA1(auth_token, URL + parámetros POST ordenados como nombre+valor)). Con
cuerpo JSON no hay parámetros: el URL lleva `bodySHA256` (hex del SHA-256 del cuerpo) y la firma cubre solo el URL.
Verificado contra https://www.twilio.com/docs/usage/security el 2026-11-04."""

import base64
import hashlib
import hmac
from urllib.parse import parse_qsl, urlsplit, urlunsplit

PUERTOS = {"http": 80, "https": 443}


def firmar(token: str, url: str, pares) -> str:
    texto = url + "".join(f"{k}{v}" for k, v in sorted(pares))
    return base64.b64encode(hmac.new(token.encode(), texto.encode(), hashlib.sha1).digest()).decode()


def variantes(url: str) -> list[str]:
    """El URL tal cual y con el puerto por defecto puesto o quitado: según el proxy, Twilio firmó una u otra forma."""
    partes = urlsplit(url)
    host = partes.hostname or ""
    if ":" in host:
        host = f"[{host}]"
    usuario = partes.netloc.rpartition("@")[0]
    prefijo = f"{usuario}@" if usuario else ""
    por_defecto = PUERTOS.get(partes.scheme)
    otras = [url]
    if partes.port is None and por_defecto:
        otras.append(urlunsplit(partes._replace(netloc=f"{prefijo}{host}:{por_defecto}")))
    elif partes.port == por_defecto:
        otras.append(urlunsplit(partes._replace(netloc=f"{prefijo}{host}")))
    return otras


def es_valida(token: str, url: str, cuerpo: bytes, firma: str) -> bool:
    if not (token and firma):
        return False
    pares = parse_qsl(cuerpo.decode("utf-8", "replace"), keep_blank_values=True)
    consulta = dict(parse_qsl(urlsplit(url).query))
    if "bodySHA256" in consulta:
        if not hmac.compare_digest(hashlib.sha256(cuerpo).hexdigest(), consulta["bodySHA256"]):
            return False
        pares = []
    return any(hmac.compare_digest(firmar(token, candidata, pares), firma) for candidata in variantes(url))
