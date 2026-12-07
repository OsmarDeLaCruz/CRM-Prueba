"""Almacén cifrado de tokens: Fernet (extra `meta`), con la llave solo en DJANGOM["META_LLAVES_TOKENS"]. Lista para poder
rotar: la primera cifra y todas descifran. El token en claro solo existe en memoria, de camino a una llamada.

Renovar depende de cómo se emitió el token, así que cada vía es un renovador registrado por nombre. Con «manual» (el
token de usuario de sistema de WhatsApp) no hay llamada que hacer: se avisa antes de que venza."""

from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from cryptography.fernet import Fernet, InvalidToken, MultiFernet
from django.contrib.contenttypes.models import ContentType
from django.utils import timezone

from djangom.acciones.models import Evento
from djangom.conf import ajuste

from . import graph
from .models import CuentaMeta, EstadoCuenta

MANUAL = "manual"
EVENTO_INVALIDO = "meta.token_invalido"
EVENTO_POR_VENCER = "meta.token_por_vencer"


class LlaveInvalida(Exception):
    """Falta META_LLAVES_TOKENS, o ninguna llave descifra lo guardado."""


class CuentaDesconocida(Exception):
    """El canal nombra una cuenta que no existe."""


def _fernet() -> MultiFernet:
    llaves = ajuste("META_LLAVES_TOKENS", None)
    if isinstance(llaves, str | bytes):
        llaves = [llaves]
    if not llaves:
        raise LlaveInvalida("Falta DJANGOM['META_LLAVES_TOKENS'].")
    try:
        return MultiFernet([Fernet(llave) for llave in llaves])
    except ValueError as error:
        raise LlaveInvalida("Una llave de META_LLAVES_TOKENS no es una llave Fernet válida.") from error


def cifrar(token: str) -> str:
    return _fernet().encrypt(token.encode()).decode()


def descifrar(cifrado: str) -> str:
    try:
        return _fernet().decrypt(cifrado.encode()).decode()
    except InvalidToken:
        raise LlaveInvalida("Ninguna llave de META_LLAVES_TOKENS descifra este token.") from None


def cuenta_de(clave: str) -> CuentaMeta:
    cuenta = CuentaMeta.objects.filter(clave=clave).first()
    if cuenta is None:
        raise CuentaDesconocida(f"No hay cuenta de Meta «{clave}».")
    return cuenta


def _publicar(cuenta: CuentaMeta, nombre: str, **datos) -> None:
    Evento.objects.create(
        nombre=nombre, content_type=ContentType.objects.get_for_model(CuentaMeta), object_id=str(cuenta.pk),
        datos={"accion": None, "salida": {"cuenta": cuenta.pk, "clave": cuenta.clave, **datos}},
    )  # fmt: skip


def marcar_invalido(cuenta: CuentaMeta, motivo: str) -> bool:
    """La cuenta queda por reautorizar. Avisa una sola vez, aunque todos los envíos en cola fallen por lo mismo."""
    cambio = CuentaMeta.objects.filter(pk=cuenta.pk, estado=EstadoCuenta.ACTIVA).update(
        estado=EstadoCuenta.REAUTORIZAR, error=str(motivo)[:2000]
    )
    cuenta.estado = EstadoCuenta.REAUTORIZAR
    if cambio:
        _publicar(cuenta, EVENTO_INVALIDO, motivo=str(motivo)[:500])
    return bool(cambio)


def token_de(cuenta: CuentaMeta) -> str:
    """El token en claro para una llamada. Vencido o por reautorizar, ni se intenta: Meta contestaría 190."""
    if cuenta.estado != EstadoCuenta.ACTIVA:
        raise graph.TokenInvalido(f"La cuenta de Meta «{cuenta.clave}» requiere reautorizar.")
    if cuenta.expira_en is not None and cuenta.expira_en <= timezone.now():
        mensaje = f"El token de la cuenta de Meta «{cuenta.clave}» venció."
        marcar_invalido(cuenta, mensaje)
        raise graph.TokenInvalido(mensaje)
    return descifrar(cuenta.token_cifrado)


def graph_de(cuenta: CuentaMeta, **opciones) -> graph.Graph:
    return graph.Graph(token_de(cuenta), **opciones)


def guardar_token(cuenta: CuentaMeta, token: str, expira_en: datetime | None) -> CuentaMeta:
    cuenta.token_cifrado, cuenta.expira_en = cifrar(token), expira_en
    cuenta.estado, cuenta.error, cuenta.avisada_en = EstadoCuenta.ACTIVA, "", None
    cuenta.save(update_fields=["token_cifrado", "expira_en", "estado", "error", "avisada_en"])
    return cuenta


def secreto_de_app() -> str:
    secreto = ajuste("META_APP_SECRET", "")
    if not secreto:
        raise graph.FaltaConfiguracion("Falta DJANGOM['META_APP_SECRET'].")
    return secreto


def _app_id() -> str:
    app_id = str(ajuste("META_APP_ID", "") or "")
    if not app_id:
        raise graph.FaltaConfiguracion("Falta DJANGOM['META_APP_ID'].")
    return app_id


_renovadores: dict[str, Callable] = {}
_verificadores: dict[str, Callable] = {}


def registrar_renovador(nombre: str, funcion: Callable, *, verificar: Callable | None = None) -> None:
    """`funcion(cuenta, token) -> (token nuevo, expira_en o None)`. Un canal registra aquí la vía de sus tokens.
    `verificar(cuenta) -> {"valido", "expira_en", "permisos"}`, si `debug_token` de graph.facebook.com no le sirve."""
    _renovadores[nombre] = funcion
    if verificar is not None:
        _verificadores[nombre] = verificar


def vias_de_renovacion() -> list[str]:
    return [MANUAL, *sorted(_renovadores)]


def _expira(segundos) -> datetime | None:
    return timezone.now() + timedelta(seconds=int(segundos)) if segundos else None


def renovar_fb_exchange(cuenta: CuentaMeta, token: str) -> tuple[str, datetime | None]:
    """Token de usuario de larga duración, como documenta `get-long-lived`."""
    cuerpo = graph.Graph().pedir("GET", "oauth/access_token", params={
        "grant_type": "fb_exchange_token", "client_id": _app_id(), "client_secret": secreto_de_app(),
        "fb_exchange_token": token,
    })  # fmt: skip
    return cuerpo["access_token"], _expira(cuerpo.get("expires_in"))


registrar_renovador("fb_exchange", renovar_fb_exchange)


def renovar(cuenta: CuentaMeta) -> bool:
    """Pide un token nuevo por la vía de la cuenta. Va fuera de toda transacción. Si otro reemplazó el token mientras
    tanto, gana ese: el cifrado es distinto cada vez, así que compararlo basta para no pisarlo."""
    funcion = _renovadores.get(cuenta.renovacion)
    if funcion is None:
        return False
    cifrado = cuenta.token_cifrado
    try:
        nuevo, expira_en = funcion(cuenta, token_de(cuenta))
    except graph.TokenInvalido as error:
        marcar_invalido(cuenta, error)
        return False
    except graph.ErrorGraph as error:
        CuentaMeta.objects.filter(pk=cuenta.pk).update(error=str(error)[:2000])
        cuenta.error = str(error)[:2000]
        return False
    campos = {"token_cifrado": cifrar(nuevo), "expira_en": expira_en, "renovada_en": timezone.now(), "error": "",
              "avisada_en": None}  # fmt: skip
    if not CuentaMeta.objects.filter(pk=cuenta.pk, token_cifrado=cifrado).update(**campos):
        return False
    for campo, valor in campos.items():
        setattr(cuenta, campo, valor)
    return True


def verificar(cuenta: CuentaMeta) -> dict:
    """Le pregunta a `debug_token` si sigue vivo y cuándo vence. `expires_at` 0 significa que no vence."""
    propio = _verificadores.get(cuenta.renovacion)
    if propio is not None:
        return propio(cuenta)
    token = descifrar(cuenta.token_cifrado)
    cabeceras = {"Authorization": f"Bearer {_app_id()}|{secreto_de_app()}"}
    cuerpo = graph.Graph().pedir("GET", "debug_token", params={"input_token": token}, cabeceras=cabeceras)
    datos = cuerpo.get("data") or {}
    vence = int(datos.get("expires_at") or 0)
    cuenta.expira_en = datetime.fromtimestamp(vence, tz=UTC) if vence else None
    CuentaMeta.objects.filter(pk=cuenta.pk).update(expira_en=cuenta.expira_en)
    if not datos.get("is_valid"):
        marcar_invalido(cuenta, (datos.get("error") or {}).get("message") or "Meta dice que el token no es válido.")
    return {"valido": bool(datos.get("is_valid")), "expira_en": cuenta.expira_en, "permisos": datos.get("scopes") or []}


def por_vencer(ahora=None):
    limite = (ahora or timezone.now()) + timedelta(days=int(ajuste("META_RENOVAR_DIAS", 7)))
    return CuentaMeta.objects.filter(estado=EstadoCuenta.ACTIVA, expira_en__isnull=False, expira_en__lte=limite)


def barrer(ahora=None) -> dict:
    """Renueva lo que se puede renovar; lo «manual» avisa una vez por token."""
    ahora = ahora or timezone.now()
    resumen = {"renovadas": 0, "avisadas": 0, "vencidas": 0}
    for cuenta in por_vencer(ahora):
        if cuenta.expira_en <= ahora:
            marcar_invalido(cuenta, f"El token de la cuenta de Meta «{cuenta.clave}» venció.")
            resumen["vencidas"] += 1
        elif cuenta.renovacion in _renovadores:
            resumen["renovadas"] += int(renovar(cuenta))
        elif cuenta.avisada_en is None:
            CuentaMeta.objects.filter(pk=cuenta.pk).update(avisada_en=ahora)
            _publicar(cuenta, EVENTO_POR_VENCER, expira_en=cuenta.expira_en.isoformat())
            resumen["avisadas"] += 1
    return resumen
