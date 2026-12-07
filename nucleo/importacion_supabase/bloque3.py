"""Bloque 3: comercial. Se importa por partes, en este orden, y cada una funciona sola."""

from . import bloque3a, bloque3b, bloque3c
from .base import Contexto


def importar(ctx: Contexto) -> None:
    bloque3a.importar(ctx)
    bloque3b.importar(ctx)
    bloque3c.importar(ctx)
