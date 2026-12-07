"""Web Push a los agentes (extra `push`: pywebpush, MPL-2.0). Apagado mientras falten las llaves VAPID.

La notificación no lleva el texto del cliente: pasa por el servicio de push del navegador y aterriza en una pantalla
bloqueada. DJANGOM["BANDEJA_PUSH_EMISOR"] (ruta punteada o función(suscripcion, carga)) reemplaza a pywebpush. El
service worker de referencia está en static/djangom/bandeja/sw.js; pedir el permiso y servirlo en su alcance es del CRM,
y en iOS exige la PWA instalada.

El endpoint lo manda el navegador, así que es dato ajeno: al suscribir solo se acepta https a un host con nombre o IP
pública, sin usuario ni contraseña; al mandar, el host se resuelve, toda IP que no sea pública rechaza el envío
(DestinoRechazado) y pywebpush conecta a la IP ya revisada, sin seguir redirecciones (djangom.red)."""

import ipaddress
import json
import logging
from types import SimpleNamespace
from urllib.parse import urlsplit

from django.utils.module_loading import import_string

from djangom import red
from djangom.conf import ajuste

from .models import Mensaje, SuscripcionPush

log = logging.getLogger(__name__)


class SuscripcionCaduca(Exception):
    """El servicio de push dijo 404 o 410: esa suscripción ya no sirve."""


class DestinoRechazado(Exception):
    """El endpoint no es https a un host público: no se le manda nada."""


def problemas_de_endpoint(endpoint: str) -> list[str]:
    """Lo que se revisa sin red, al suscribir. Un nombre que resuelve adentro se ataja al mandar."""
    try:
        partes = urlsplit(endpoint)
        partes.port  # noqa: B018 - un puerto que no es número lanza ValueError
    except ValueError:
        return ["El endpoint de push no es una URL válida."]
    problemas = []
    if partes.scheme.lower() != "https":
        problemas.append("El endpoint de push va por https.")
    host = (partes.hostname or "").lower()
    if not host:
        problemas.append("El endpoint de push no tiene host.")
    elif host == "localhost" or host.endswith((".localhost", ".local", ".internal")):
        problemas.append("El endpoint de push no puede ser un host local.")
    else:
        try:
            ipaddress.ip_address(host)
        except ValueError:
            pass
        else:
            if not red.ip_permitida(host):
                problemas.append("El endpoint de push apunta a una dirección que no es pública.")
    if partes.username is not None or partes.password is not None:
        problemas.append("El endpoint de push no lleva usuario ni contraseña.")
    return problemas


class _SesionFija:
    """Lo que pywebpush usa de requests.Session (`post`), por la conexión de IP fijada de djangom.red."""

    def post(self, endpoint, timeout=None, data=None, headers=None):
        problemas = problemas_de_endpoint(endpoint)
        if problemas:
            raise DestinoRechazado(" ".join(problemas))
        partes = urlsplit(endpoint)
        puerto = partes.port or 443
        ips = red.resolver(partes.hostname, puerto)
        if not ips or not all(red.ip_permitida(ip) for ip in ips):
            raise DestinoRechazado(f"{partes.hostname} apunta a una dirección que no es pública.")
        ruta = (partes.path or "/") + (f"?{partes.query}" if partes.query else "")
        conexion = red.HTTPSFijo(partes.hostname, ips[0], port=puerto, timeout=timeout)
        try:
            conexion.request("POST", ruta, body=data, headers=headers or {})
            respuesta = conexion.getresponse()
            cuerpo = respuesta.read(64 * 1024).decode("utf-8", "replace")
            return SimpleNamespace(status_code=respuesta.status, reason=respuesta.reason, text=cuerpo,
                                   headers=dict(respuesta.getheaders()))  # fmt: skip
        finally:
            conexion.close()


def clave_publica() -> str:
    return ajuste("BANDEJA_VAPID_PUBLICA", "") or ""


def emisor_webpush(suscripcion: SuscripcionPush, carga: dict) -> None:
    from pywebpush import WebPushException, webpush

    try:
        webpush(
            subscription_info={"endpoint": suscripcion.endpoint,
                               "keys": {"p256dh": suscripcion.p256dh, "auth": suscripcion.auth}},
            data=json.dumps(carga), vapid_private_key=ajuste("BANDEJA_VAPID_PRIVADA", ""),
            vapid_claims={"sub": ajuste("BANDEJA_VAPID_SUB", "")}, timeout=10,
            requests_session=_SesionFija(),
        )  # fmt: skip
    except WebPushException as error:
        if getattr(error.response, "status_code", None) in (404, 410):
            raise SuscripcionCaduca(str(error)) from error
        raise


def _emisor():
    propio = ajuste("BANDEJA_PUSH_EMISOR", None)
    if propio:
        return import_string(propio) if isinstance(propio, str) else propio
    if clave_publica() and ajuste("BANDEJA_VAPID_PRIVADA", ""):
        return emisor_webpush
    return None


def destinatarios(conversacion) -> list[int]:
    """Quien la atiende; sin asignar, los agentes de la bandeja."""
    if conversacion.asignado_a_id:
        return [conversacion.asignado_a_id]
    return list(conversacion.bandeja.agentes.values_list("pk", flat=True))


def avisar(mensaje_id: int) -> int:
    """Avisa de un mensaje entrante; devuelve cuántos avisos salieron. Un aviso caído no estorba al mensaje."""
    emisor = _emisor()
    if emisor is None:
        return 0
    mensaje = Mensaje.objects.select_related("conversacion__bandeja").get(pk=mensaje_id)
    conversacion = mensaje.conversacion
    carga = {"titulo": conversacion.bandeja.nombre, "texto": "Mensaje nuevo", "conversacion": conversacion.pk}
    enviados = 0
    for suscripcion in SuscripcionPush.objects.filter(usuario_id__in=destinatarios(conversacion)):
        try:
            emisor(suscripcion, carga)
            enviados += 1
        except SuscripcionCaduca:
            suscripcion.delete()
        except Exception:
            log.exception("No salió el aviso push a la suscripción %s", suscripcion.pk)
    return enviados
