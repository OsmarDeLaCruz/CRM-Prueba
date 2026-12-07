"""Filtros de las pantallas de automatizaciones (fase E)."""

import json

from django import template

register = template.Library()

TONOS = {
    "hecha": "bien",
    "aprobada": "bien",
    "fallida": "error",
    "rechazada": "error",
    "esperando": "aviso",
    "aprobacion": "aviso",
    "pendiente": "activo",
    "corriendo": "activo",
}


@register.filter
def de(diccionario, llave):
    """`errores|de:nombre`: lo de una llave armada en la plantilla; lista vacía si no está."""
    if not isinstance(diccionario, dict):
        return []
    return diccionario.get(str(llave), [])


@register.filter
def tono(estado) -> str:
    return TONOS.get(str(estado), "neutro")


@register.filter
def json_bonito(valor) -> str:
    return json.dumps(valor, ensure_ascii=False, indent=2, default=str)
