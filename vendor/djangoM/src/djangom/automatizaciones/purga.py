"""Purga del outbox: los Evento viejos que ya leyó todo lector y que ninguna ejecución viva necesita.

Banco de carga 2026-10-31: tres años dejaban 200 mil eventos en el outbox y nada los borraba. Se corre a diario
(`manage.py automatizaciones purgar` o `purgar_eventos()` desde el cron) con AUTOMATIZACIONES_RETENCION_DIAS (90).

No se borra lo pendiente:
- lo que algún lector (Avance) no ha leído: solo hasta la marca más baja; sin ningún Avance, nada;
- lo que está dentro de la retención (incluye el margen del repaso, que es de segundos);
- el evento de una EjecucionDeRegla que no ha terminado (pendiente, corriendo, esperando o en aprobación).
Se borra en lotes por pk para no armar una transacción enorme ni bloquear la tabla.
"""

from datetime import timedelta

from django.db.models import Min

from djangom import contexto
from djangom.acciones.models import Evento
from djangom.conf import ajuste

from .models import Avance, EjecucionDeRegla, Estado

VIVAS = (Estado.PENDIENTE, Estado.CORRIENDO, Estado.ESPERANDO, Estado.APROBACION)
LOTE = 5000


def purgar_eventos(dias: int | None = None, *, lote: int = LOTE) -> int:
    """Borra los eventos purgables y devuelve cuántos. `dias` (o el ajuste) nunca baja de 1."""
    dias = max(1, int(dias if dias is not None else ajuste("AUTOMATIZACIONES_RETENCION_DIAS", 90)))
    marca = Avance.objects.aggregate(m=Min("ultimo_evento"))["m"]
    if not marca:
        return 0
    limite = contexto.ahora() - timedelta(days=dias)
    vivas = EjecucionDeRegla.objects.filter(estado__in=VIVAS, evento__isnull=False).values("evento_id")
    candidatos = Evento.objects.filter(pk__lte=marca, fecha__lt=limite).exclude(pk__in=vivas).order_by("pk")
    borrados = 0
    while True:
        pks = list(candidatos.values_list("pk", flat=True)[:lote])
        if not pks:
            return borrados
        borrados += Evento.objects.filter(pk__in=pks).delete()[1].get(Evento._meta.label, 0)
