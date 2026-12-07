"""Lo que nadie más recoge: reintentos vencidos, trabajos cuyo encolado se perdió y la retención de lo crudo. Lo corre el
periódico de Procrastinate, o `manage.py bandeja_barrer` desde cron cuando no hay cola. Se puede correr las veces que
sea: enviar y procesar reclaman antes de actuar."""

from datetime import timedelta

from django.db.models import Q
from django.utils import timezone

from djangom.conf import ajuste

from . import colas, entrada, salida, tareas
from .models import AcuseAdelantado, AdjuntoDeMensaje, Cambio, EstadoAdjunto, EventoEntrante

LOTE = 200
# Un trabajo recién encolado no cuenta como perdido: se le da este margen antes de tocarlo.
MARGEN_SEGUNDOS = 30


def _eventos(ahora):
    vencido = Q(proximo_intento__isnull=True, recibido_en__lte=ahora - timedelta(seconds=MARGEN_SEGUNDOS))
    vencido |= Q(proximo_intento__lte=ahora)
    return EventoEntrante.objects.filter(
        vencido, procesado_en__isnull=True, intentos__lt=int(ajuste("BANDEJA_ENTRADA_INTENTOS", 6))
    ).order_by("pk")


def _mensajes(ahora):
    """Lo que `enviar` reclamaría ya, con el mismo predicado: solo el primero en cola de cada conversación (los de atrás no
    podrían reclamarse y gastarían el lote), vencidos (también los de `proximo_intento` nulo) y libres."""
    return salida.reclamables(ahora).order_by("pk")


def barrer(*, ahora=None) -> dict:
    ahora = ahora or timezone.now()
    resumen = {"eventos": 0, "mensajes": 0, "adjuntos": 0, "purgados": 0}
    for pk in _eventos(ahora).values_list("pk", flat=True)[:LOTE]:
        colas.despachar(tareas.encolar_evento, pk, en_el_momento=lambda pk=pk: entrada.procesar(pk))
        resumen["eventos"] += 1
    for pk, conversacion in _mensajes(ahora).values_list("pk", "conversacion_id")[:LOTE]:
        colas.despachar(tareas.encolar_envio, pk, conversacion, en_el_momento=lambda pk=pk: salida.enviar(pk))
        resumen["mensajes"] += 1
    atorados = AdjuntoDeMensaje.objects.filter(
        estado=EstadoAdjunto.PENDIENTE, mensaje__creado__lte=ahora - timedelta(seconds=MARGEN_SEGUNDOS)
    )
    for pk in atorados.order_by().values_list("mensaje_id", flat=True).distinct()[:LOTE]:
        salida.programar_adjuntos(pk)
        resumen["adjuntos"] += 1
    resumen["purgados"] = purgar(ahora=ahora)
    return resumen


def purgar(*, ahora=None) -> int:
    """Lo crudo lleva datos personales: se borra a los BANDEJA_RETENCION_DIAS. Nunca un evento sin procesar."""
    corte = (ahora or timezone.now()) - timedelta(days=max(int(ajuste("BANDEJA_RETENCION_DIAS", 30)), 1))
    borrados = EventoEntrante.objects.filter(procesado_en__lt=corte).delete()[0]
    borrados += Cambio.objects.filter(fecha__lt=corte).delete()[0]
    borrados += AcuseAdelantado.objects.filter(creado__lt=corte).delete()[0]
    return borrados
