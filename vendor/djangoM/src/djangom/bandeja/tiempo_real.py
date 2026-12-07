"""SSE de cambios, con la misma lectura que el sondeo (`leer`). Los eventos dicen qué conversación cambió, nunca su
contenido, y cada lectura vuelve a filtrar por lo que el usuario ve.

Una conexión abierta ocupa un worker: con gunicorn síncrono se apaga con BANDEJA_SSE=False y el navegador sondea.
La conexión se cierra a los BANDEJA_SSE_MAX_SEGUNDOS y EventSource reconecta con `Last-Event-ID`, así no se acumulan
conexiones muertas tras un proxy.

shortcut: sondea la tabla cada BANDEJA_SSE_SEGUNDOS; con muchos agentes conviene despertar con LISTEN/NOTIFY."""

import asyncio
import json
import time

from asgiref.sync import sync_to_async

from djangom import permisos
from djangom.conf import ajuste

from .models import Bandeja, Cambio

LATIDO_SEGUNDOS = 20
LOTE = 200


def _visibles(usuario):
    return Cambio.objects.filter(bandeja__in=permisos.visibles(usuario, Bandeja).values("pk"))


def cursor_actual(usuario) -> int:
    return _visibles(usuario).order_by("-pk").values_list("pk", flat=True).first() or 0


def leer(usuario, desde: int, limite: int = LOTE) -> list[dict]:
    filas = _visibles(usuario).filter(pk__gt=desde).order_by("pk")[:limite]
    return [
        {"id": c.pk, "bandeja": c.bandeja_id, "conversacion": c.conversacion_id, "tipo": c.tipo,
         "fecha": c.fecha.isoformat()}
        for c in filas
    ]  # fmt: skip


def _como_sse(cambio: dict) -> str:
    return f"id: {cambio['id']}\nevent: cambio\ndata: {json.dumps(cambio)}\n\n"


def _pausa() -> float:
    return float(ajuste("BANDEJA_SSE_SEGUNDOS", 2))


def _maximo() -> float:
    return float(ajuste("BANDEJA_SSE_MAX_SEGUNDOS", 55))


def flujo(usuario, desde: int):
    """Para WSGI."""
    fin, latido = time.monotonic() + _maximo(), time.monotonic() + LATIDO_SEGUNDOS
    yield "retry: 3000\n\n"
    while True:
        cambios = leer(usuario, desde)
        for cambio in cambios:
            desde = cambio["id"]
            yield _como_sse(cambio)
        if time.monotonic() >= fin:
            return
        if not cambios:
            if time.monotonic() >= latido:
                latido = time.monotonic() + LATIDO_SEGUNDOS
                yield ": latido\n\n"
            time.sleep(_pausa())


async def flujo_asincrono(usuario, desde: int):
    """Para ASGI: un generador síncrono ahí se consumiría entero antes de mandar el primer byte."""
    fin, latido = time.monotonic() + _maximo(), time.monotonic() + LATIDO_SEGUNDOS
    yield "retry: 3000\n\n"
    while True:
        cambios = await sync_to_async(leer)(usuario, desde)
        for cambio in cambios:
            desde = cambio["id"]
            yield _como_sse(cambio)
        if time.monotonic() >= fin:
            return
        if not cambios:
            if time.monotonic() >= latido:
                latido = time.monotonic() + LATIDO_SEGUNDOS
                yield ": latido\n\n"
            await asyncio.sleep(_pausa())
