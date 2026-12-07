"""Hoja de contactos: no pone filas propias (edita los contactos ya sembrados); deja lo que usa el escenario para
filtrar y buscar. Las celdas y las filas del masivo las toma k6 de la propia página, como las ve una persona."""

from .base import Contexto

DEPENDE = ("contactos",)


def sembrar(ctx: Contexto) -> dict:
    return {
        "responsables": [u.pk for u in ctx.vendedores[:50]],
        "palabras": ["perez", "industrial", "gomez sa", "logistica", "jose", "hernandez cruz", "quimica", "ana"],
    }
