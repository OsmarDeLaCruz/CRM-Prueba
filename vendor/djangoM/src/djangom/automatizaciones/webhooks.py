"""Webhooks: los secretos de una regla, la firma HMAC y el paso que manda un POST a otro sistema.

Firma, igual de ida y de vuelta: `X-Djangom-Firma: sha256=<hex>`, HMAC-SHA256 del cuerpo crudo con el secreto.

    import hmac, hashlib
    esperado = "sha256=" + hmac.new(secreto.encode(), cuerpo, hashlib.sha256).hexdigest()

Anti-SSRF del saliente: solo https (http solo con AUTOMATIZACIONES_WEBHOOK_PERMITIR_HTTP, para local), sin usuario ni
contraseña en la URL, con lista opcional de hosts (AUTOMATIZACIONES_WEBHOOK_HOSTS). Al mandar, el host se resuelve y
toda IP que no sea pública (privada, loopback, link-local, multicast, reservada, sin especificar; IPv4 e IPv6, también
la IPv4 dentro de una IPv6) se rechaza; la conexión va a la IP ya revisada, así que un DNS que cambia entre revisar y
conectar no la lleva a la red interna. Una redirección no se sigue: cuenta como falla.
"""

import hashlib
import hmac
import http.client
import json
import logging
import secrets
import time
from urllib.parse import urlsplit

from djangom.conf import ajuste
from djangom.red import HTTPFijo as _HTTPFijo
from djangom.red import HTTPSFijo as _HTTPSFijo
from djangom.red import ip_permitida
from djangom.red import resolver as _resolver

log = logging.getLogger(__name__)

ENCABEZADO_FIRMA = "X-Djangom-Firma"
ENCABEZADO_ID = "X-Djangom-Id"
INTENTOS = 3
ESPERAS = (0.5, 2.0)  # entre el 1.º y el 2.º intento, y entre el 2.º y el 3.º
RESPUESTA_MAX = 64 * 1024  # lo que se lee de la respuesta
EXTRACTO = 2000  # lo que se guarda de ella en la salida del paso


class WebhookRechazado(Exception):
    """El destino no se permite (esquema, host o IP): no se reintenta."""


def nuevo_secreto() -> str:
    return secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def firma(secreto: str, cuerpo: bytes) -> str:
    return "sha256=" + hmac.new(secreto.encode(), cuerpo, hashlib.sha256).hexdigest()


def firma_valida(secreto: str, cuerpo: bytes, recibida: str) -> bool:
    return bool(secreto) and hmac.compare_digest(firma(secreto, cuerpo), recibida or "")


def problemas_de_url(url: str) -> list[str]:
    """Lo que se revisa sin red, al crear la regla y otra vez al mandar."""
    try:
        partes = urlsplit(url)
        partes.port  # noqa: B018 - un puerto que no es número lanza ValueError
    except ValueError:
        return ["La URL del webhook no es válida."]
    permitidos = ("https", "http") if ajuste("AUTOMATIZACIONES_WEBHOOK_PERMITIR_HTTP", False) else ("https",)
    problemas = []
    if partes.scheme.lower() not in permitidos:
        problemas.append("El webhook saliente solo va por https.")
    if not partes.hostname:
        problemas.append("La URL del webhook no tiene host.")
    if partes.username is not None or partes.password is not None:
        problemas.append("La URL del webhook no lleva usuario ni contraseña.")
    hosts = [h.lower() for h in ajuste("AUTOMATIZACIONES_WEBHOOK_HOSTS", []) or []]
    if hosts and partes.hostname and partes.hostname.lower() not in hosts:
        problemas.append(f"El host {partes.hostname} no está en AUTOMATIZACIONES_WEBHOOK_HOSTS.")
    return problemas


def destino(url: str) -> tuple[str, str, int, str, str]:
    """(esquema, host, puerto, ruta, ip revisada) o WebhookRechazado. Si una sola IP del host es interna se rechaza
    todo: escoger la pública dejaría que el DNS decida."""
    problemas = problemas_de_url(url)
    if problemas:
        raise WebhookRechazado(" ".join(problemas))
    partes = urlsplit(url)
    esquema = partes.scheme.lower()
    puerto = partes.port or (443 if esquema == "https" else 80)
    host = partes.hostname
    try:
        ips = _resolver(host, puerto)
    except OSError as error:
        raise OSError(f"No se pudo resolver {host}: {error}") from error
    if not ips:
        raise OSError(f"No se pudo resolver {host}.")
    for ip in ips:
        if not ip_permitida(ip):
            raise WebhookRechazado(f"{host} apunta a una dirección que no es pública ({ip}).")
    ruta = partes.path or "/"
    if partes.query:
        ruta += "?" + partes.query
    return esquema, host, puerto, ruta, ips[0]


def _enviar(url: str, cuerpo: bytes, encabezados: dict, timeout: float) -> tuple[int, bytes]:
    esquema, host, puerto, ruta, ip = destino(url)
    clase = _HTTPSFijo if esquema == "https" else _HTTPFijo
    conexion = clase(host, ip, port=puerto, timeout=timeout)
    try:
        conexion.request("POST", ruta, body=cuerpo, headers=encabezados)
        respuesta = conexion.getresponse()
        return respuesta.status, respuesta.read(RESPUESTA_MAX)
    finally:
        conexion.close()


def _dormir(segundos: float) -> None:
    time.sleep(segundos)


def mandar(url: str, datos, secreto: str, id_entrega: str) -> dict:
    """POST de `datos` en JSON, firmado. Hasta INTENTOS veces si la red falla o responde 5xx, 408 o 429; un destino
    rechazado, una redirección o cualquier otro 4xx fallan de una vez. Devuelve {"estado", "respuesta", "intentos"};
    si no hubo 2xx, lanza RuntimeError con lo mismo en `args[1]`."""
    cuerpo = json.dumps(datos, ensure_ascii=False, separators=(",", ":"), default=str).encode()
    encabezados = {
        "Content-Type": "application/json",
        "User-Agent": "djangom-automatizaciones",
        ENCABEZADO_FIRMA: firma(secreto, cuerpo),
        ENCABEZADO_ID: id_entrega,
    }
    timeout = float(ajuste("AUTOMATIZACIONES_WEBHOOK_TIMEOUT", 5))
    ultimo = None
    for intento in range(1, INTENTOS + 1):
        try:
            estado, crudo = _enviar(url, cuerpo, encabezados, timeout)
        except WebhookRechazado:
            raise
        except (OSError, http.client.HTTPException) as error:
            ultimo = {"estado": None, "respuesta": f"{type(error).__name__}: {error}"[:EXTRACTO], "intentos": intento}
        else:
            ultimo = {"estado": estado, "respuesta": crudo.decode("utf-8", "replace")[:EXTRACTO], "intentos": intento}
            if 200 <= estado < 300:
                return ultimo
            if not (estado >= 500 or estado in (408, 429)):
                break
        if intento < INTENTOS:
            _dormir(ESPERAS[intento - 1])
    raise RuntimeError(_motivo(ultimo), ultimo)


def _motivo(resultado: dict) -> str:
    estado = resultado["estado"]
    if estado is None:
        return f"El webhook no respondió tras {resultado['intentos']} intentos: {resultado['respuesta']}"
    if 300 <= estado < 400:
        return f"El webhook respondió {estado} (redirección): no se sigue."
    return f"El webhook respondió {estado} tras {resultado['intentos']} intento(s)."
