"""El reloj de un ticket: la única fuente de vencimiento y de vencido. Reloj corrido, sin horario laboral.

Las horas corren en los grupos abierto y proceso, y se detienen en espera, resuelto y cerrado. Al reanudarse, cada
vencimiento se recorre lo que duró detenido, salvo el que ya había pasado cuando se detuvo: pedirle algo al cliente no
borra un incumplimiento, y el vencimiento conserva su fecha para no avisarse dos veces. Justo en la fecha aún no vence.

Sin modelos ni base, salvo `q_vencido`, que dice lo mismo que `esta_vencido` para filtrar en SQL.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta

from django.db import models
from django.db.models import F, Q
from django.utils import timezone


class GrupoEstado(models.TextChoices):
    ABIERTO = "abierto", "Abierto"
    PROCESO = "proceso", "En proceso"
    ESPERA = "espera", "En espera del cliente"
    RESUELTO = "resuelto", "Resuelto"
    CERRADO = "cerrado", "Cerrado"


VIVOS = frozenset({GrupoEstado.ABIERTO, GrupoEstado.PROCESO, GrupoEstado.ESPERA})
FINALES = frozenset({GrupoEstado.RESUELTO, GrupoEstado.CERRADO})
DETIENEN = frozenset({GrupoEstado.ESPERA, GrupoEstado.RESUELTO, GrupoEstado.CERRADO})
TIPOS = {"respuesta": "vence_respuesta", "resolucion": "vence_resolucion"}


def vencimiento(inicio: datetime, horas: int | None, pausa_segundos: int = 0) -> datetime | None:
    """`inicio` más las horas de la política y lo que el reloj ya estuvo detenido; sin política, None."""
    if horas is None:
        return None
    return inicio + timedelta(hours=horas, seconds=pausa_segundos)


def recorrer(vence: datetime | None, detenido_desde: datetime, reanudado: datetime) -> datetime | None:
    """El vencimiento al reanudar: se recorre lo que duró detenido si aún no había pasado al detenerse."""
    if vence is None or vence < detenido_desde:
        return vence
    return vence + (reanudado - detenido_desde)


def esta_vencido(
    vence: datetime | None, ahora: datetime, detenido_desde: datetime | None = None, cumplido: bool = False
) -> bool:
    """Con el reloj detenido se compara contra el momento en que se detuvo: una pausa no hace vencer nada."""
    if vence is None or cumplido:
        return False
    return vence < (detenido_desde or ahora)


def transcurrido(
    inicio: datetime, fin: datetime, pausa_segundos: int = 0, detenido_desde: datetime | None = None
) -> int:
    """Segundos con el reloj corriendo entre `inicio` y `fin`: quita las pausas pasadas y la que sigue abierta."""
    segundos = (fin - inicio).total_seconds() - pausa_segundos
    if detenido_desde is not None:
        segundos -= (fin - detenido_desde).total_seconds()
    return max(0, int(segundos))


def q_vencido(tipo: str, ahora: datetime | None = None) -> Q:
    """`esta_vencido` en SQL para los tickets vivos, por tipo («respuesta» o «resolucion»)."""
    campo = TIPOS[tipo]
    ahora = ahora or timezone.now()
    condicion = Q(estado__grupo__in=VIVOS) & (
        Q(detenido_desde__isnull=True, **{f"{campo}__lt": ahora})
        | Q(detenido_desde__isnull=False, **{f"{campo}__lt": F("detenido_desde")})
    )
    return condicion & Q(primera_respuesta__isnull=True) if tipo == "respuesta" else condicion


def q_cualquier_vencido(ahora: datetime | None = None) -> Q:
    ahora = ahora or timezone.now()
    return q_vencido("respuesta", ahora) | q_vencido("resolucion", ahora)


@dataclass(frozen=True)
class Reloj:
    respuesta_vencida: bool
    resolucion_vencida: bool
    detenido: bool

    @property
    def vencido(self) -> bool:
        return self.respuesta_vencida or self.resolucion_vencida


def de_ticket(ticket, ahora: datetime | None = None) -> Reloj:
    """El reloj de un ticket. Uno final ya no vence: su resultado queda en los segundos que guardó."""
    ahora = ahora or timezone.now()
    final = ticket.estado.grupo in FINALES
    respondido = final or ticket.primera_respuesta is not None
    return Reloj(
        respuesta_vencida=esta_vencido(ticket.vence_respuesta, ahora, ticket.detenido_desde, respondido),
        resolucion_vencida=esta_vencido(ticket.vence_resolucion, ahora, ticket.detenido_desde, final),
        detenido=ticket.detenido_desde is not None,
    )
