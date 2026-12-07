"""Lo que una persona o un agente hace con las cuentas y los eventos de Meta. Toda función pública tiene su acción. La
bitácora dice qué cambió y nunca el token."""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from djangom.auditoria import Evento, registrar
from djangom.bandeja.models import Bandeja

from . import enrutador, tokens
from .models import CuentaMeta, EstadoEvento, EventoMeta

ORIGEN = "meta"


def _revisar_via(renovacion: str) -> None:
    if renovacion not in tokens.vias_de_renovacion():
        raise ValidationError({"renovacion": f"Las vías son: {', '.join(tokens.vias_de_renovacion())}."})


def crear_cuenta(usuario, *, clave: str, nombre: str, tipo: str, token: str, id_externo: str = "", expira_en=None,
                 renovacion: str = tokens.MANUAL) -> CuentaMeta:  # fmt: skip
    _revisar_via(renovacion)
    if CuentaMeta.objects.filter(clave=clave).exists():
        raise ValidationError({"clave": "Ya hay una cuenta con esa clave."})
    cuenta = CuentaMeta.objects.create(clave=clave, nombre=nombre, tipo=tipo, id_externo=id_externo, expira_en=expira_en,
                                       renovacion=renovacion, token_cifrado=tokens.cifrar(token))  # fmt: skip
    registrar(cuenta, usuario, Evento.CREADO, {"clave": [None, clave], "tipo": [None, tipo]}, origen=ORIGEN)
    return cuenta


def reemplazar_token(usuario, cuenta: CuentaMeta, token: str, expira_en=None) -> CuentaMeta:
    """El camino de vuelta de una cuenta por reautorizar: la deja activa."""
    tokens.guardar_token(cuenta, token, expira_en)
    registrar(cuenta, usuario, Evento.CAMPO, {"token": ["***", "***"]}, origen=ORIGEN)
    return cuenta


def renovar_token(usuario, cuenta: CuentaMeta) -> CuentaMeta:
    if cuenta.renovacion == tokens.MANUAL:
        raise ValidationError("Esta cuenta se renueva a mano: genera un token nuevo y reemplázalo.")
    if not tokens.renovar(cuenta):
        raise ValidationError(cuenta.error or "No se pudo renovar el token.")
    registrar(cuenta, usuario, Evento.CAMPO, {"token": ["***", "***"]}, origen=ORIGEN)
    return cuenta


def verificar_token(usuario, cuenta: CuentaMeta) -> dict:
    return tokens.verificar(cuenta)


def eliminar_cuenta(usuario, cuenta: CuentaMeta) -> None:
    usada = Bandeja.objects.filter(credencial=cuenta.clave).values_list("nombre", flat=True)[:5]
    if usada:
        raise ValidationError(f"La usan estas bandejas: {', '.join(usada)}.")
    registrar(cuenta, usuario, Evento.BORRADO, {"clave": [cuenta.clave, None]}, origen=ORIGEN)
    cuenta.delete()


def reenrutar_evento(usuario, evento: EventoMeta) -> EventoMeta:
    """Otra oportunidad a un evento que se quedó sin destino o atascado. No duplica mensajes."""
    if evento.estado not in (EstadoEvento.PENDIENTE, EstadoEvento.SIN_DESTINO):
        raise ValidationError("Solo se vuelve a enrutar un evento pendiente o sin destino.")
    EventoMeta.objects.filter(pk=evento.pk).update(estado=EstadoEvento.PENDIENTE, intentos=0, error="",
                                                   proximo_intento=timezone.now())  # fmt: skip
    pk = evento.pk
    transaction.on_commit(lambda: enrutador.enrutar(pk), robust=True, using=enrutador.base())
    evento.refresh_from_db()
    return evento

