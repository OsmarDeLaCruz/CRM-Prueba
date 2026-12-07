"""Instagram Login: del código de OAuth al token de 60 días, y su renovación. Los hosts y parámetros están citados en el
docstring del paquete. Cada token viaja en la consulta porque así lo documenta Meta; `meta.graph` lo saca de la bitácora."""

from datetime import timedelta
from urllib.parse import urlencode

from django.core import signing
from django.core.exceptions import ValidationError
from django.utils import timezone

from djangom.conf import ajuste
from djangom.meta import graph, tokens

HOST = "https://graph.instagram.com"
HOST_OAUTH = "https://api.instagram.com"
AUTORIZAR = "https://www.instagram.com/oauth/authorize"
VIA = "instagram"
PERMISOS = "instagram_business_basic,instagram_business_manage_messages,instagram_business_manage_comments"
CAMPOS = "messages,message_echoes,message_reactions,message_edit,messaging_postbacks,messaging_seen,comments,live_comments"
SAL_ESTADO = "djangom.canal_instagram.login"
ESTADO_MAX_SEGUNDOS = 3600
DIAS_TOKEN = 60


def _app_id() -> str:
    valor = str(ajuste("CANAL_INSTAGRAM_APP_ID", "") or "")
    if not valor:
        raise graph.FaltaConfiguracion("Falta DJANGOM['CANAL_INSTAGRAM_APP_ID'].")
    return valor


def _secreto() -> str:
    valor = ajuste("CANAL_INSTAGRAM_APP_SECRET", "")
    if not valor:
        raise graph.FaltaConfiguracion("Falta DJANGOM['CANAL_INSTAGRAM_APP_SECRET'].")
    return valor


def cliente(cuenta) -> graph.Graph:
    return tokens.graph_de(cuenta, base=HOST)


def _plano(cuerpo: dict) -> dict:
    """Meta documenta estas respuestas envueltas en `data` en unas páginas y planas en otras."""
    datos = cuerpo.get("data")
    if isinstance(datos, list) and datos and isinstance(datos[0], dict):
        return datos[0]
    return cuerpo


def _expira(cuerpo: dict):
    return timezone.now() + timedelta(seconds=int(cuerpo.get("expires_in") or DIAS_TOKEN * 86400))


def url_de_autorizacion(bandeja, usuario, redirect_uri: str) -> str:
    """Adonde mandar a la persona. `state` firmado ata la vuelta a esta bandeja y a este usuario: es el CSRF del flujo."""
    estado = signing.dumps({"b": bandeja.pk, "u": usuario.pk}, salt=SAL_ESTADO)
    return f"{AUTORIZAR}?" + urlencode({"client_id": _app_id(), "redirect_uri": redirect_uri, "response_type": "code",
                                        "scope": PERMISOS, "state": estado})  # fmt: skip


def revisar_estado(estado: str, bandeja, usuario) -> None:
    try:
        datos = signing.loads(estado, salt=SAL_ESTADO, max_age=ESTADO_MAX_SEGUNDOS)
    except signing.BadSignature:
        raise ValidationError({"estado": "El estado no es válido o ya venció: vuelve a autorizar."}) from None
    if datos != {"b": bandeja.pk, "u": usuario.pk}:
        raise ValidationError({"estado": "Esa autorización es de otra bandeja o de otra persona."})


def canjear_codigo(codigo: str, redirect_uri: str) -> tuple[str, object]:
    """(token de 60 días, expira_en). Meta agrega «#_» al código en la redirección, y no es parte de él. El código es de un
    solo uso: no se reintenta a ciegas."""
    corto = _plano(graph.Graph(base=HOST_OAUTH, sin_version=True).pedir(
        "POST", "oauth/access_token", idempotente=False, data={
            "client_id": _app_id(), "client_secret": _secreto(), "grant_type": "authorization_code",
            "redirect_uri": redirect_uri, "code": codigo.removesuffix("#_"),
        },
    ))  # fmt: skip
    largo = graph.Graph(base=HOST, sin_version=True).pedir("GET", "access_token", params={
        "grant_type": "ig_exchange_token", "client_secret": _secreto(), "access_token": corto["access_token"],
    })  # fmt: skip
    return largo["access_token"], _expira(largo)


def renovar(cuenta, token: str) -> tuple[str, object]:
    """El renovador de la vía «instagram». Meta exige 24 h de edad: `meta` solo lo pide en los últimos META_RENOVAR_DIAS."""
    cuerpo = graph.Graph(base=HOST, sin_version=True).pedir("GET", "refresh_access_token", params={
        "grant_type": "ig_refresh_token", "access_token": token,
    })  # fmt: skip
    return cuerpo["access_token"], _expira(cuerpo)


def de_la_cuenta(conexion: graph.Graph) -> dict:
    """`user_id` es el id que llega en los webhooks; `id` es otro, de la app."""
    return _plano(conexion.pedir("GET", "me", params={"fields": "user_id,username,account_type"}))


def suscribir(conexion: graph.Graph, ig_id: str) -> None:
    """Sin esto, Meta no avisa de esta cuenta aunque la app esté suscrita. Repetirlo no cambia nada."""
    campos = ajuste("CANAL_INSTAGRAM_CAMPOS", CAMPOS)
    cuerpo = conexion.pedir("POST", f"{ig_id}/subscribed_apps", params={"subscribed_fields": campos}, idempotente=True)
    if not cuerpo.get("success"):
        raise graph.ErrorGraph("Meta no confirmó la suscripción de la cuenta a los webhooks.")


def verificar(cuenta) -> dict:
    """`debug_token` de graph.facebook.com no es para estos tokens, y con él una cuenta sana quedaría por reautorizar."""
    try:
        datos = de_la_cuenta(cliente(cuenta))
    except graph.TokenInvalido as error:
        tokens.marcar_invalido(cuenta, error)
        return {"valido": False, "expira_en": cuenta.expira_en, "permisos": []}
    return {"valido": bool(datos.get("user_id")), "expira_en": cuenta.expira_en, "permisos": []}
