"""Lo que una persona o un agente hace con el correo y el núcleo de la bandeja no cubre. Cada función pública tiene su
acción en `acciones.py`, que revisa permiso y alcance."""

import uuid

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.urls import NoReverseMatch, reverse

from djangom.auditoria import Evento, registrar
from djangom.bandeja import servicios as bandeja_servicios
from djangom.bandeja.models import (
    AdjuntoDeMensaje,
    Bandeja,
    Cambio,
    Conversacion,
    Direccion,
    EstadoConversacion,
    IdentidadDeCanal,
    Mensaje,
    base,
)
from djangom.candados import bloquear

from . import cabeceras, hilos, saliente, saneo
from .canal import CanalCorreo
from .models import AsuntoDeConversacion, CorreoDeMensaje, MotivoSupresion, Supresion

ORIGEN = "canal_correo"


def _exigir_correo(bandeja: Bandeja) -> None:
    if bandeja.canal != CanalCorreo.slug:
        raise ValidationError({"id": "Esa bandeja no es de correo."})


def _direccion(valor: str, campo: str = "direccion") -> str:
    normal = cabeceras.normalizar_direccion(valor)
    if not normal:
        raise ValidationError({campo: "Esa dirección de correo no es válida."})
    return normal


def correo_de(mensaje: Mensaje) -> CorreoDeMensaje | None:
    if not mensaje.id_externo:
        return None
    return CorreoDeMensaje.objects.filter(bandeja_id=mensaje.bandeja_id, id_externo=mensaje.id_externo).first()


def html_para_mostrar(mensaje: Mensaje) -> str:
    """El HTML limpio con las imágenes en línea servidas por `adjuntos`, que exige permiso. Va en un `<iframe sandbox>`."""
    fila = correo_de(mensaje)
    if fila is None or not fila.html:
        return ""
    urls = {}
    listos = AdjuntoDeMensaje.objects.filter(mensaje=mensaje, adjunto__isnull=False)
    por_externo = dict(listos.values_list("id_externo", "adjunto_id"))
    for cid, externo in fila.cids.items():
        if externo in por_externo:
            try:
                urls[cid] = reverse("djangom_adjuntos:descargar", args=[por_externo[externo]])
            except NoReverseMatch:
                break
    return saneo.cids_a_urls(fila.html, urls)


def iniciar(usuario, bandeja: Bandeja, direccion: str, *, asunto: str, texto: str = "", archivos=(), nombre: str = "",
            contacto=None) -> Mensaje:  # fmt: skip
    """Escribirle primero a alguien. A diferencia de `bandeja.iniciar`, normaliza la dirección (si no, su respuesta caería
    en otra identidad) y cada correo nuevo es su propia conversación, con su asunto."""
    _exigir_correo(bandeja)
    direccion = _direccion(direccion)
    asunto = cabeceras.limpiar_asunto(asunto)
    if not asunto:
        raise ValidationError({"asunto": "Un correo necesita asunto."})
    with transaction.atomic(using=base()):
        identidad, creada = IdentidadDeCanal.objects.get_or_create(
            bandeja=bandeja, id_externo=direccion,
            defaults={"nombre_visible": cabeceras.limpiar(nombre)[:200], "correo": direccion, "contacto": contacto},
        )  # fmt: skip
        if not creada and contacto is not None and identidad.contacto_id is None:
            identidad.contacto = contacto
            identidad.save(update_fields=["contacto"])
        conversacion = Conversacion.objects.create(bandeja=bandeja, identidad=identidad,
                                                   hilo_externo=f"saliente:{uuid.uuid4()}")  # fmt: skip
        AsuntoDeConversacion.objects.create(conversacion=conversacion, asunto=asunto)
        return bandeja_servicios.responder(usuario, conversacion, texto, archivos=archivos)


def por_revisar(bandeja: Bandeja):
    """Las conversaciones de correos sin autenticar que nadie ha ligado ni resuelto. Resolverla es descartarla: un correo
    nuevo la reabre."""
    _exigir_correo(bandeja)
    return (
        Conversacion.objects.filter(bandeja=bandeja, identidad__id_externo__startswith=cabeceras.PREFIJO_SIN_AUTENTICAR)
        .exclude(estado=EstadoConversacion.RESUELTA).select_related("bandeja", "identidad__contacto", "asignado_a")
    )  # fmt: skip


def revision_de(conversacion: Conversacion) -> dict | None:
    """Por qué está en revisión, según su último correo: None si no lo está. `cita_conversacion` es la plática del dueño de la
    dirección que el correo dice continuar."""
    id_identidad = conversacion.identidad.id_externo
    if not cabeceras.es_sin_autenticar(id_identidad):
        return None
    externo = (
        conversacion.mensajes.filter(direccion=Direccion.ENTRANTE).order_by("-pk").values_list("id_externo", flat=True).first()
    )
    fila = CorreoDeMensaje.objects.filter(bandeja_id=conversacion.bandeja_id, id_externo=externo).first()
    autenticacion = fila.autenticacion if fila else None
    motivo = cabeceras.motivo_sin_autenticar(autenticacion) or "sin_dato"
    direccion = cabeceras.direccion_de_identidad(id_identidad)
    citados = cabeceras.ids_de(fila.referencias)[::-1] if fila else []
    return {
        "motivo": motivo, "detalle": cabeceras.MOTIVOS_SIN_AUTENTICAR[motivo], "direccion": direccion,
        "autenticacion": autenticacion, "cita_conversacion": hilos.conversacion_citada(conversacion.bandeja, direccion, citados),
    }  # fmt: skip


def ligar_conversacion(usuario, conversacion: Conversacion, contacto) -> Conversacion:
    """Una persona dice de quién es esta conversación, y vale solo para ella: lo que se revisó fue este correo y no la dirección,
    y quien falsifica escribe la misma. Pasa a una identidad propia (`cabeceras.identidad_ligada`) con ese contacto, y se le
    puede contestar. La identidad real de la dirección no se toca: un correo autenticado después no hereda el contacto ni entra
    aquí, y lo que llegue sin autenticar vuelve a revisión. Como aquí ya no entra nada, el bot y las reglas no ven esta
    conversación: la sigue una persona. Si la dirección ya es de otro contacto, también por otra conversación ligada, se rechaza: la respuesta le llegaría a él."""
    with transaction.atomic(using=base()):
        conversacion = (
            bloquear(Conversacion.objects.select_related("bandeja", "identidad"), "identidad").get(pk=conversacion.pk)
        )
        _exigir_correo(conversacion.bandeja)
        antes = conversacion.identidad
        if not cabeceras.es_sin_autenticar(antes.id_externo):
            raise ValidationError({"id": "Esa conversación no está en revisión."})
        direccion = cabeceras.direccion_de_identidad(antes.id_externo)
        de_otro = IdentidadDeCanal.objects.filter(
            Q(id_externo=direccion) | Q(correo=direccion), bandeja=conversacion.bandeja, contacto__isnull=False
        ).exclude(contacto=contacto)
        if de_otro.exists():
            raise ValidationError({"contacto_id": "Esa dirección ya está ligada a otro contacto."})
        ligada = IdentidadDeCanal.objects.create(
            bandeja=conversacion.bandeja, id_externo=cabeceras.identidad_ligada(conversacion.pk, direccion),
            nombre_visible=antes.nombre_visible, correo=direccion, contacto=contacto,
        )  # fmt: skip
        conversacion.identidad = ligada
        conversacion.save(update_fields=["identidad"])
        registrar(conversacion, usuario, Evento.CAMPO, {"contacto": [None, contacto.pk], "identidad": [antes.pk, ligada.pk]},
                  origen=ORIGEN)  # fmt: skip
        Cambio.anotar(conversacion, "identidad")
    return conversacion


def suprimir(usuario, bandeja: Bandeja, direccion: str, detalle: str = "") -> Supresion:
    """Deja de mandarle a esa dirección por esta bandeja. Si ya estaba, se queda con su motivo original."""
    _exigir_correo(bandeja)
    direccion = _direccion(direccion)
    with transaction.atomic(using=base()):
        fila = saliente.suprimir(bandeja, direccion, MotivoSupresion.MANUAL, detalle)
        if fila is None:
            return Supresion.objects.get(bandeja=bandeja, direccion=direccion)
        registrar(bandeja, usuario, Evento.CAMPO, {"supresion": [None, direccion]}, origen=ORIGEN)
    return fila


def quitar_supresion(usuario, supresion: Supresion) -> None:
    """Vuelve a permitirla, por ejemplo cuando el destinatario pidió que le escriban. Queda en la bitácora de la bandeja."""
    with transaction.atomic(using=base()):
        registrar(supresion.bandeja, usuario, Evento.CAMPO, {"supresion": [supresion.direccion, None]}, origen=ORIGEN)
        supresion.delete()
