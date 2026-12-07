"""Ajustes de djangoM: un solo diccionario `DJANGOM` en los settings del proyecto que lo usa.

    DJANGOM = {"PERIODO_ANIO_MIN": 2020}

Cada módulo declara sus llaves y su valor por defecto en el punto donde las lee, con `ajuste()`.
"""

from django.conf import settings


def ajuste(nombre: str, defecto):
    """El valor de `DJANGOM[nombre]` en los settings, o `defecto` si el proyecto no lo fijó."""
    return getattr(settings, "DJANGOM", {}).get(nombre, defecto)
