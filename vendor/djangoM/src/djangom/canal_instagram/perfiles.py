"""El nombre de quien escribe: el DM solo trae su IGSID. Meta lo da solo si esa persona ya le escribió a la cuenta."""

import logging

from django.core.exceptions import ValidationError

from djangom.bandeja.models import Bandeja, Cambio, IdentidadDeCanal
from djangom.conf import ajuste
from djangom.meta import graph, tokens

from . import login

log = logging.getLogger(__name__)


def traer(bandeja, igsid: str) -> str:
    """El nombre que da Meta. La ruta lleva el IGSID, que escribió un tercero: solo dígitos."""
    if not igsid.isdigit():
        raise ValidationError("Ese id no es un IGSID.")
    cuenta = tokens.cuenta_de(bandeja.credencial)
    try:
        datos = login.cliente(cuenta).pedir("GET", igsid, params={"fields": "name,username"})
    except graph.TokenInvalido as error:
        tokens.marcar_invalido(cuenta, error)
        raise
    return str(datos.get("name") or datos.get("username") or "")[:200]


def aplicar(identidad: IdentidadDeCanal, nombre: str) -> bool:
    if not nombre or nombre == identidad.nombre_visible:
        return False
    identidad.nombre_visible = nombre
    identidad.save(update_fields=["nombre_visible"])
    for conversacion in identidad.conversaciones.all():
        Cambio.anotar(conversacion, "identidad")
    return True


def completar_nombre(bandeja_id: int, igsid: str) -> None:
    """Al confirmar un DM de alguien sin nombre. Es adorno: una falla no toca el mensaje, que ya está a salvo, y se vuelve
    a intentar con su siguiente DM."""
    if not ajuste("CANAL_INSTAGRAM_PERFILES", True):
        return
    identidad = IdentidadDeCanal.objects.filter(bandeja_id=bandeja_id, id_externo=igsid, nombre_visible="").first()
    if identidad is None:
        return
    try:
        aplicar(identidad, traer(Bandeja.objects.get(pk=bandeja_id), igsid))
    except (graph.ErrorGraph, tokens.CuentaDesconocida, tokens.LlaveInvalida, ValidationError) as error:
        log.info("Instagram: sin nombre para la identidad %s: %s", identidad.pk, error)
