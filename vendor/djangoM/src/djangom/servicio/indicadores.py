"""Indicadores de servicio, agregados en SQL y con los tiempos sin pausas. Son dos lecturas distintas:

- Cola viva (`abiertos`, `vencidos`): cómo está hoy, sin importar la fecha de creación ni el periodo elegido.
- Flujo del periodo, mes o rango de djangom.periodo (`creados`, `resueltos`, tiempos): cada cosa cuenta en el periodo en
  que ocurrió. Un ticket reabierto deja de contar como resuelto hasta que se vuelva a resolver.
"""

from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal

from django.db.models import Avg, Count, Q

from . import reloj
from .reloj import VIVOS

CENTESIMA = Decimal("0.01")


@dataclass(frozen=True)
class Indicadores:
    creados: int
    abiertos: int
    vencidos: int
    resueltos: int
    horas_primera_respuesta: Decimal | None
    horas_resolucion: Decimal | None


def _horas(segundos) -> Decimal | None:
    if segundos is None:
        return None
    return (Decimal(str(segundos)) / 3600).quantize(CENTESIMA, rounding=ROUND_HALF_UP)


def resumen(qs, periodo, ahora: datetime | None = None) -> Indicadores:
    """Los indicadores de `qs` (ya filtrado por lo que el usuario ve): la cola viva de hoy y el flujo de `periodo`."""
    inicio, fin = periodo.inicio_dt(), periodo.fin_dt()
    creados = Q(creado__gte=inicio, creado__lt=fin)
    abiertos = Q(estado__grupo__in=VIVOS)
    vencidos = qs.filter(abiertos).filter(reloj.q_cualquier_vencido(ahora)).count()
    fotos = qs.order_by().aggregate(
        creados=Count("pk", filter=creados),
        abiertos=Count("pk", filter=abiertos),
        resueltos=Count("pk", filter=Q(resuelto_en__gte=inicio, resuelto_en__lt=fin)),
        respuesta=Avg("segundos_respuesta", filter=Q(primera_respuesta__gte=inicio, primera_respuesta__lt=fin)),
        resolucion=Avg("segundos_resolucion", filter=Q(resuelto_en__gte=inicio, resuelto_en__lt=fin)),
    )
    return Indicadores(
        creados=fotos["creados"],
        abiertos=fotos["abiertos"],
        vencidos=vencidos,
        resueltos=fotos["resueltos"],
        horas_primera_respuesta=_horas(fotos["respuesta"]),
        horas_resolucion=_horas(fotos["resolucion"]),
    )
