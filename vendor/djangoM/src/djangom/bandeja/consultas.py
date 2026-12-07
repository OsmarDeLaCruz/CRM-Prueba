"""Lecturas de la bandeja, en Python, para las pantallas de cada CRM y para las acciones. Reciben al usuario y solo
devuelven lo que él ve. Sin periodo no se filtra por fecha; con él, por última actividad."""

from datetime import datetime, timedelta

from django.db.models import F, Q
from django.utils import timezone

from djangom import permisos
from djangom.texto import buscar

from .models import Conversacion, Mensaje


def conversaciones(usuario, *, bandeja_id=None, estado=None, asignado=None, contacto_id=None, q: str = "", periodo=None):
    """`asignado`: un id, «yo» o «nadie». `q` busca en la persona y en los mensajes."""
    qs = permisos.visibles(usuario, Conversacion.objects.select_related("bandeja", "identidad__contacto", "asignado_a"))
    if bandeja_id is not None:
        qs = qs.filter(bandeja_id=bandeja_id)
    if estado:
        qs = qs.filter(estado=estado)
    if asignado == "yo":
        qs = qs.filter(asignado_a=usuario)
    elif asignado == "nadie":
        qs = qs.filter(asignado_a__isnull=True)
    elif asignado is not None:
        qs = qs.filter(asignado_a_id=asignado)
    if contacto_id is not None:
        qs = qs.filter(identidad__contacto_id=contacto_id)
    if periodo is not None:
        qs = qs.filter(ultima_actividad_en__date__range=(periodo.desde, periodo.hasta))
    if q:
        por_persona = buscar(Conversacion.objects.all(), q, ["identidad__busqueda"],
                             campos_telefono=["identidad__telefono"])  # fmt: skip
        por_mensaje = buscar_mensajes(usuario, q, bandeja_id=bandeja_id)
        qs = qs.filter(Q(pk__in=por_persona.values("pk")) | Q(pk__in=por_mensaje.values("conversacion_id")))
    return qs


def esperando_respuesta(usuario, *, desde=None, periodo=None, bandeja_id=None):
    """Las que le deben respuesta a la persona: su último entrante es posterior al último saliente, o nadie le ha
    contestado. De la que lleva más esperando a la más reciente, para rescatar lo olvidado. `desde` (fecha o fecha y
    hora) y `periodo` acotan el último entrante; ninguno de los dos excluye a las resueltas."""
    qs = conversaciones(usuario, bandeja_id=bandeja_id).filter(
        Q(ultimo_saliente_en__isnull=True) | Q(ultimo_entrante_en__gt=F("ultimo_saliente_en")),
        ultimo_entrante_en__isnull=False,
    )
    if desde is not None:
        campo = "ultimo_entrante_en__gte" if isinstance(desde, datetime) else "ultimo_entrante_en__date__gte"
        qs = qs.filter(**{campo: desde})
    if periodo is not None:
        qs = qs.filter(ultimo_entrante_en__date__range=(periodo.desde, periodo.hasta))
    return qs.order_by("ultimo_entrante_en", "pk")


def sin_actividad(usuario, *, dias: int | None = None, antes_de=None, bandeja_id=None, estado=None):
    """Las que no se mueven desde hace `dias` (para un trabajo o un reporte) o desde antes de la fecha `antes_de` (para
    una pantalla o un agente: una fecha concreta, no una ventana que se mueve sola). La más olvidada primero."""
    if (dias is None) == (antes_de is None):
        raise ValueError("sin_actividad pide `dias` o `antes_de`, uno de los dos.")
    qs = conversaciones(usuario, bandeja_id=bandeja_id, estado=estado)
    if dias is not None:
        qs = qs.filter(ultima_actividad_en__lt=timezone.now() - timedelta(days=dias))
    else:
        qs = qs.filter(ultima_actividad_en__date__lt=antes_de)
    return qs.order_by("ultima_actividad_en", "pk")


def buscar_mensajes(usuario, q: str, *, bandeja_id=None):
    """Los mensajes con todas las palabras de `q`, sin acentos ni mayúsculas, del más nuevo al más viejo."""
    qs = permisos.visibles(usuario, Mensaje.objects.select_related("conversacion__identidad", "enviado_por"))
    if bandeja_id is not None:
        qs = qs.filter(bandeja_id=bandeja_id)
    return buscar(qs, q, ["busqueda"]).order_by("-momento", "-pk")


def mensajes(conversacion: Conversacion):
    return conversacion.mensajes.select_related("enviado_por").prefetch_related("adjuntos__adjunto")


def ultimos_mensajes(conversacion: Conversacion, limite: int = 200) -> list[Mensaje]:
    """Los últimos, en orden de lectura: una conversación larga no se pinta entera."""
    filas = list(mensajes(conversacion).order_by("-momento", "-pk")[:limite])
    filas.reverse()
    return filas
