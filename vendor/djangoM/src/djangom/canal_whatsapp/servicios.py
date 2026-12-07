"""Lo propio de WhatsApp que una persona o un agente dispara. Responder y escribir texto siguen siendo de `bandeja`: aquí
está conectar el número, las plantillas y recuperar un medio. Toda función pública tiene su acción."""

from functools import partial

from django.core.exceptions import ValidationError
from django.db import transaction

from djangom.auditoria import Evento, registrar
from djangom.bandeja import salida
from djangom.bandeja import servicios as bandeja_servicios
from djangom.bandeja.models import AdjuntoDeMensaje, Bandeja, EstadoAdjunto, Mensaje, base
from djangom.meta import enrutador
from djangom.meta.models import CuentaMeta

from . import identidades, plantillas, ruteo
from .apps import OBJETO

ORIGEN = "canal_whatsapp"


def exigir_canal(bandeja: Bandeja) -> None:
    if bandeja.canal != plantillas.SLUG:
        raise ValidationError("Esa bandeja no es de WhatsApp.")


def conectar(usuario, bandeja: Bandeja, *, phone_number_id: str, waba_id: str, cuenta: str) -> Bandeja:
    """Liga la bandeja a su número, su cuenta de WhatsApp y su token. Lo que llegó antes para ese número entra ahora."""
    exigir_canal(bandeja)
    if not CuentaMeta.objects.filter(clave=cuenta).exists():
        raise ValidationError({"cuenta": "No hay una cuenta de Meta con esa clave."})
    if ruteo.bandeja_de_numero(phone_number_id) not in (None, bandeja):
        raise ValidationError({"phone_number_id": "Ese número ya está en otra bandeja activa."})
    bandeja.config = {**bandeja.config, "phone_number_id": phone_number_id, "waba_id": waba_id}
    bandeja.credencial = cuenta
    bandeja.save(update_fields=["config", "credencial"])
    registrar(bandeja, usuario, Evento.CAMPO, {"phone_number_id": [None, phone_number_id], "waba_id": [None, waba_id],
                                               "credencial": [None, cuenta]}, origen=ORIGEN)  # fmt: skip
    transaction.on_commit(partial(enrutador.reenrutar_sin_destino, OBJETO), robust=True, using=base())
    return bandeja


def sincronizar_plantillas(usuario, bandeja: Bandeja) -> dict:
    exigir_canal(bandeja)
    return plantillas.sincronizar(bandeja)


def enviar_plantilla(usuario, conversacion, nombre: str, idioma: str = "", variables=None) -> Mensaje:
    """La regla de la ventana no aplica: es justo lo que se puede mandar con ella cerrada."""
    exigir_canal(conversacion.bandeja)
    fila = plantillas.elegir(conversacion.bandeja, nombre, idioma)
    _, texto = plantillas.armar(fila, variables)
    return bandeja_servicios.responder(usuario, conversacion, texto, plantilla={
        "nombre": fila.nombre, "idioma": fila.idioma, "variables": dict(variables or {}),
    })  # fmt: skip


def iniciar_con_plantilla(usuario, bandeja: Bandeja, destino: str, nombre: str, idioma: str = "", variables=None,
                          nombre_visible: str = "") -> Mensaje:  # fmt: skip
    """Escribirle primero a un teléfono o a un BSUID. Si ya se conoce a esa persona, sigue su conversación."""
    exigir_canal(bandeja)
    destino = identidades.destino_de(bandeja, destino)
    fila = plantillas.elegir(bandeja, nombre, idioma)
    _, texto = plantillas.armar(fila, variables)
    return bandeja_servicios.iniciar(usuario, bandeja, destino, texto=texto, nombre=nombre_visible, plantilla={
        "nombre": fila.nombre, "idioma": fila.idioma, "variables": dict(variables or {}),
    })  # fmt: skip


def redescargar_adjunto(usuario, fila: AdjuntoDeMensaje) -> AdjuntoDeMensaje:
    """Otra tanda para un medio cuya descarga se agotó, como tras reponer un token vencido. Meta lo guarda 7 días."""
    exigir_canal(fila.mensaje.bandeja)
    if fila.estado != EstadoAdjunto.FALLIDO:
        raise ValidationError("Solo se vuelve a bajar un adjunto cuya descarga falló.")
    AdjuntoDeMensaje.objects.filter(pk=fila.pk).update(estado=EstadoAdjunto.PENDIENTE, intentos=0, error="")
    fila.refresh_from_db()
    transaction.on_commit(partial(salida.programar_adjuntos, fila.mensaje_id), robust=True, using=base())
    return fila
