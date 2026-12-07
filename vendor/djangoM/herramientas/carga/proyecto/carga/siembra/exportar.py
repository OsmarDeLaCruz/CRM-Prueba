"""Exportar: usa el listado de contactos que ya trae la siembra de contactos (Excel y PDF) y, si están sembrados,
los exportes de catalogo y ventas. Sin filas propias; solo las palabras que filtran el listado."""

from .base import Contexto

DEPENDE = ("contactos",)


def sembrar(ctx: Contexto) -> dict:
    return {"palabras": ["perez", "industrial", "logistica", "quimica", "hernandez cruz"]}
