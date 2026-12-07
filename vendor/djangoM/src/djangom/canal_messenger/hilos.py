"""Conversation Routing mínimo: saber cuándo otra app tiene el hilo, y dejarla. Nunca se toma ni se pide el control."""

from datetime import UTC, datetime
from functools import partial

from django.contrib.contenttypes.models import ContentType
from django.db import IntegrityError, transaction
from django.db.models import F
from django.utils import timezone

from djangom.acciones.models import Evento
from djangom.bandeja import salida
from djangom.bandeja.models import (
    AdjuntoDeMensaje,
    Cambio,
    Conversacion,
    Direccion,
    EstadoConversacion,
    EstadoEntrega,
    IdentidadDeCanal,
    Mensaje,
    base,
)
from djangom.conf import ajuste

from .models import HiloMessenger

EVENTO = "canal_messenger.hilo_cambiado"
LLAVES_TRASPASO = ("pass_thread_control", "take_thread_control")


def app_propia() -> str:
    return str(ajuste("META_APP_ID", "") or "")


def momento_de(milisegundos) -> datetime | None:
    try:
        return datetime.fromtimestamp(int(milisegundos) / 1000, tz=UTC)
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def conversacion_de(bandeja, psid: str) -> Conversacion | None:
    return Conversacion.objects.filter(bandeja=bandeja, identidad__id_externo=psid, hilo_externo="").first()


def ajeno(conversacion) -> bool:
    return HiloMessenger.objects.filter(conversacion=conversacion, ajeno=True).exists()


def de_quien(conversacion) -> dict:
    fila = HiloMessenger.objects.filter(conversacion=conversacion).first()
    es_ajeno = bool(fila and fila.ajeno)
    return {"ajeno": es_ajeno, "app_id": fila.app_id if es_ajeno else app_propia()}


def marcar(conversacion, *, es_ajeno: bool, app_id: str = "", momento=None) -> bool:
    """True si cambió de manos. Lo más viejo que lo ya sabido no cuenta: Meta no ordena los traspasos con los mensajes."""
    momento = momento or timezone.now()
    fila = HiloMessenger.objects.filter(conversacion=conversacion).first()
    if fila is None:
        if not es_ajeno:
            return False
        fila = HiloMessenger.objects.create(conversacion=conversacion, ajeno=False, momento=momento)
    elif momento < fila.momento:
        return False
    cambio = fila.ajeno != es_ajeno
    fila.ajeno, fila.app_id, fila.momento = es_ajeno, (app_id if es_ajeno else "")[:64], momento
    fila.save(update_fields=["ajeno", "app_id", "momento"])
    if cambio:
        Evento.objects.create(
            nombre=EVENTO, content_type=ContentType.objects.get_for_model(Conversacion), object_id=str(conversacion.pk),
            datos={"accion": None, "salida": {"bandeja": conversacion.bandeja_id, "conversacion": conversacion.pk,
                                              "ajeno": es_ajeno, "app_id": fila.app_id}},
        )  # fmt: skip
        Cambio.anotar(conversacion, "hilo")
    return cambio


def aplicar_traspaso(bandeja, psid: str, evento: dict) -> bool:
    """`messaging_handovers`. El `metadata` lo escribe la otra app y no se guarda. Sin persona conocida no hay qué marcar:
    su primer mensaje en `standby` lo hará."""
    for llave in LLAVES_TRASPASO:
        datos = evento.get(llave)
        if not isinstance(datos, dict):
            continue
        conversacion = conversacion_de(bandeja, psid)
        if conversacion is None:
            return False
        nuevo = str(datos.get("new_owner_app_id") or "")
        # `pass` se manda a quien recibe el hilo, y un traspaso de Meta Business Agent puede omitir al nuevo dueño.
        es_ajeno = bool(nuevo) and nuevo != app_propia() if llave == "pass_thread_control" else nuevo != app_propia()
        return marcar(conversacion, es_ajeno=es_ajeno, app_id=nuevo, momento=momento_de(evento.get("timestamp")))
    return False


def registrar_de_otra_app(bandeja, psid: str, mid: str, *, direccion: str, tipo: str, cuerpo: str, adjuntos=(), momento=None,
                          id_respuesta_a: str = "") -> Mensaje | None:  # fmt: skip
    """Guarda lo que pasó en un hilo ajeno, para que quien lo retome tenga la historia. A propósito no pasa por
    `entrada.aplicar_entrante`: eso avisa al bot, a las reglas y al push, y aquí responde otra app. Corre en la transacción
    del evento."""
    if Mensaje.objects.filter(bandeja=bandeja, id_externo=mid).exists():
        return None
    identidad, _ = IdentidadDeCanal.objects.get_or_create(bandeja=bandeja, id_externo=psid[:255])
    Conversacion.objects.get_or_create(identidad=identidad, hilo_externo="", defaults={"bandeja": bandeja})
    conversacion = Conversacion.objects.select_for_update().get(identidad=identidad, hilo_externo="")
    ahora, momento = timezone.now(), momento or timezone.now()
    entrante = direccion == Direccion.ENTRANTE
    try:
        with transaction.atomic(using=base()):
            mensaje = Mensaje.objects.create(
                bandeja=bandeja, conversacion=conversacion, direccion=direccion, tipo=tipo,
                cuerpo=cuerpo.replace("\x00", ""), id_externo=mid[:255], id_respuesta_a=id_respuesta_a[:255],
                estado="" if entrante else EstadoEntrega.ENVIADO, contaminado=True, momento=momento,
            )  # fmt: skip
    except IntegrityError:
        return None
    cambios = {"ultima_actividad_en": ahora}
    if entrante:
        cambios |= {"sin_leer": F("sin_leer") + 1, "estado": EstadoConversacion.ABIERTA,
                    "ultimo_entrante_en": max(conversacion.ultimo_entrante_en or momento, momento)}  # fmt: skip
    Conversacion.objects.filter(pk=conversacion.pk).update(**cambios)
    if not entrante:
        salida.refrescar_saliente(conversacion.pk)
    for adjunto in adjuntos:
        AdjuntoDeMensaje.objects.create(mensaje=mensaje, url_externa=adjunto.url, nombre=adjunto.nombre[:255],
                                        mime=adjunto.mime[:100])  # fmt: skip
    if adjuntos:
        transaction.on_commit(partial(salida.programar_adjuntos, mensaje.pk), robust=True, using=base())
    Cambio.anotar(conversacion, "mensaje")
    return mensaje
