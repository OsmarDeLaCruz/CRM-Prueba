"""Lo periódico de Meta: tokens por vencer, eventos sin enrutar, retención y lo que cada canal registre. Lo corre el
periódico de Procrastinate, o `manage.py meta_barrer` desde cron cuando no hay cola. Se puede correr las veces que sea."""

import logging
from collections.abc import Callable
from datetime import timedelta

from django.db.models import Q
from django.utils import timezone

from djangom.conf import ajuste

from . import enrutador, tokens
from .models import EstadoEvento, EventoMeta

log = logging.getLogger(__name__)

LOTE = 200
MARGEN_SEGUNDOS = 30
INTENTOS_ENRUTAR = 6

_barridos: dict[str, Callable[[], dict | None]] = {}


def registrar_barrido(nombre: str, funcion: Callable[[], dict | None]) -> None:
    """Un canal suma su trabajo periódico, como sincronizar plantillas."""
    _barridos[nombre] = funcion


def purgar(*, ahora=None) -> int:
    """Lo crudo lleva datos personales: se borra a los META_RETENCION_DIAS. Nunca un evento pendiente."""
    corte = (ahora or timezone.now()) - timedelta(days=max(int(ajuste("META_RETENCION_DIAS", 30)), 1))
    return EventoMeta.objects.filter(recibido_en__lt=corte).exclude(estado=EstadoEvento.PENDIENTE).delete()[0]


def _pendientes(ahora):
    vencido = Q(proximo_intento__isnull=True, recibido_en__lte=ahora - timedelta(seconds=MARGEN_SEGUNDOS))
    vencido |= Q(proximo_intento__lte=ahora)
    return EventoMeta.objects.filter(vencido, estado=EstadoEvento.PENDIENTE, intentos__lt=INTENTOS_ENRUTAR).order_by("pk")


def barrer(*, ahora=None) -> dict:
    ahora = ahora or timezone.now()
    resumen = {"tokens": tokens.barrer(ahora), "eventos": 0}
    for pk in list(_pendientes(ahora).values_list("pk", flat=True)[:LOTE]):
        enrutador.enrutar(pk)
        resumen["eventos"] += 1
    resumen["purgados"] = purgar(ahora=ahora)
    for nombre, funcion in _barridos.items():
        try:
            resumen[nombre] = funcion()
        except Exception:
            log.exception("Falló el barrido %s de Meta", nombre)
            resumen[nombre] = {"error": True}
    return resumen
