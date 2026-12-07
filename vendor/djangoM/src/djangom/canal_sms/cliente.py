"""Cliente de la API de Messages de Twilio con `httpx`, sin el SDK: POST /2010-04-01/Accounts/{sid}/Messages.json con
autenticación básica y cuerpo de formulario. Twilio no tiene llave de idempotencia para Messages, así que un envío cuya
respuesta se pierde después de que Twilio lo aceptó no se reintenta solo: sale como fallido «sin respuesta» y una persona
decide, porque reintentar es cobrar y mandar dos veces."""

import httpx

from djangom.bandeja.canales import ResultadoEnvio
from djangom.conf import ajuste

TIEMPO = httpx.Timeout(15.0, connect=5.0)
# Fallar antes de conectar es seguro de reintentar; fallar después de mandar el cuerpo, no.
SEGURAS = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)


def _http() -> httpx.Client:
    return httpx.Client(timeout=TIEMPO, follow_redirects=False)


def _base() -> str:
    return str(ajuste("CANAL_SMS_API", "https://api.twilio.com")).rstrip("/")


def _json(respuesta: httpx.Response) -> dict:
    try:
        cuerpo = respuesta.json()
    except ValueError:
        return {}
    return cuerpo if isinstance(cuerpo, dict) else {}


def _espera(respuesta: httpx.Response) -> int:
    try:
        return min(max(int(respuesta.headers.get("Retry-After", 0)), 0), 3600)
    except ValueError:
        return 0


def enviar(credenciales: dict, datos: dict) -> tuple[ResultadoEnvio, int | None]:
    """(resultado, código de error de Twilio si lo hubo). Una excepción de red nunca sale de aquí."""
    sid, token = credenciales.get("account_sid", ""), credenciales.get("auth_token", "")
    if not (sid and token):
        return ResultadoEnvio.definitivo("Faltan account_sid o auth_token en las credenciales de la bandeja."), None
    try:
        with _http() as http:
            respuesta = http.post(f"{_base()}/2010-04-01/Accounts/{sid}/Messages.json", data=datos, auth=(sid, token))
    except SEGURAS as error:
        return ResultadoEnvio.reintentar(f"Sin conexión con Twilio: {type(error).__name__}."), None
    except httpx.HTTPError as error:
        return ResultadoEnvio.definitivo(
            f"Twilio no respondió ({type(error).__name__}); el SMS pudo haber salido."
        ), None
    cuerpo = _json(respuesta)
    if respuesta.status_code in (200, 201):
        if cuerpo.get("sid"):
            return ResultadoEnvio.enviado(str(cuerpo["sid"])), None
        return ResultadoEnvio.definitivo("Twilio aceptó el envío sin devolver su SID; revísalo en su consola."), None
    codigo, texto = cuerpo.get("code"), str(cuerpo.get("message") or "")[:300]
    detalle = f"Twilio {respuesta.status_code}" + (f" ({codigo}): {texto}" if codigo else f": {texto}" if texto else "")
    if respuesta.status_code == 429:
        return ResultadoEnvio.reintentar(detalle, espera_segundos=_espera(respuesta)), codigo
    if respuesta.status_code >= 500:
        return ResultadoEnvio.reintentar(detalle), codigo
    return ResultadoEnvio.definitivo(detalle), codigo


def ping(credenciales: dict) -> tuple[bool, str]:
    sid, token = credenciales.get("account_sid", ""), credenciales.get("auth_token", "")
    if not (sid and token):
        return False, "Faltan account_sid o auth_token."
    try:
        with _http() as http:
            respuesta = http.get(f"{_base()}/2010-04-01/Accounts/{sid}.json", auth=(sid, token))
    except httpx.HTTPError as error:
        return False, f"Sin conexión con Twilio: {type(error).__name__}."
    if respuesta.status_code != 200:
        return False, f"Twilio respondió {respuesta.status_code}."
    estado = _json(respuesta).get("status", "")
    return estado == "active", f"Cuenta {estado}."
