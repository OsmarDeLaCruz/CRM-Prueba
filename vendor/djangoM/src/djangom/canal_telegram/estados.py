"""El estado de un chat: si se le puede escribir. Corre dentro del proceso de un evento o tras un envío fallido."""

from django.contrib.contenttypes.models import ContentType
from django.db import transaction
from django.utils import timezone

from djangom.acciones.models import Evento
from djangom.bandeja.models import Cambio, Conversacion, base

from .models import EstadoChat, EstadoDeChat

EVENTO = "canal_telegram.estado_chat"


def cerrado(bandeja_id: int, chat_id: str) -> bool:
    filas = EstadoDeChat.objects.filter(bandeja_id=bandeja_id, chat_id=chat_id)
    return filas.exclude(estado=EstadoChat.ACTIVO).exists()


def aplicar(bandeja, chat_id: str, estado: str, *, momento=None, motivo: str = "") -> EstadoDeChat | None:
    """Anota el cambio si es nuevo y no es más viejo que lo que ya se sabe. Un chat sin problemas no necesita fila."""
    momento = momento or timezone.now()
    with transaction.atomic(using=base()):
        fila = EstadoDeChat.objects.select_for_update().filter(bandeja=bandeja, chat_id=chat_id).first()
        if fila is None and estado == EstadoChat.ACTIVO:
            return None
        if fila is not None and (fila.estado == estado or momento < fila.desde):
            return fila
        fila, _ = EstadoDeChat.objects.update_or_create(
            bandeja=bandeja, chat_id=chat_id, defaults={"estado": estado, "desde": momento, "motivo": motivo[:200]}
        )
        Evento.objects.create(
            nombre=EVENTO, content_type=ContentType.objects.get_for_model(EstadoDeChat), object_id=str(fila.pk),
            datos={"accion": None, "salida": {"bandeja": bandeja.pk, "chat": chat_id, "estado": estado,
                                              "motivo": fila.motivo}},
        )  # fmt: skip
        for conversacion in Conversacion.objects.filter(bandeja=bandeja, identidad__id_externo=chat_id):
            Cambio.anotar(conversacion, "estado_chat")
    return fila
