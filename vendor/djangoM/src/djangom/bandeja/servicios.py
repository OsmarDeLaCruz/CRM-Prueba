"""Lo que una persona o un agente hace en la bandeja. Toda función pública tiene su acción (`acciones.py`), que revisa
permiso y alcance; aquí viven las reglas. Lo que un canal admite se pregunta a `capacidades` y a `ventana`."""

import re
import uuid
from functools import wraps

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from djangom import contexto, permisos
from djangom.acciones.models import CuentaDeServicio
from djangom.adjuntos import servicios as adjuntos
from djangom.auditoria import Evento, registrar
from djangom.candados import bloquear

from . import canales, entrada, puente_bot, push, salida
from .apps import MODULO
from .models import (
    Bandeja,
    Cambio,
    Conversacion,
    Direccion,
    EstadoConversacion,
    EstadoEntrega,
    EventoEntrante,
    IdentidadDeCanal,
    Mensaje,
    SuscripcionPush,
    TipoMensaje,
)
from .models import base as _base

ORIGEN = "bandeja"
EDITAR = f"{MODULO}.editar"
# Un secreto en `config` acabaría en la bitácora de la acción: los secretos van en BANDEJA_CREDENCIALES.
PARECE_SECRETO = re.compile(r"token|secret|password|contrasena|llave|api_?key", re.I)


def _en_transaccion(funcion):
    """El candado de `_bloquear` y lo que se escribe después van juntos, también si se llama sin pasar por el ejecutor."""

    @wraps(funcion)
    def envuelta(*args, **kwargs):
        with transaction.atomic(using=_base()):
            return funcion(*args, **kwargs)

    return envuelta


def _revisar_config(config: dict) -> None:
    sospechosas = sorted(str(k) for k in config if PARECE_SECRETO.search(str(k)))
    if sospechosas:
        raise ValidationError({"config": f"Los secretos van en BANDEJA_CREDENCIALES, no aquí: {', '.join(sospechosas)}."})


def _agentes_validos(ids) -> list:
    personas = list(get_user_model().objects.filter(pk__in=set(ids), is_active=True))
    if len(personas) != len(set(ids)):
        raise ValidationError({"agentes": "Algún agente no existe o está inactivo."})
    return personas


def crear_bandeja(usuario, *, nombre: str, canal: str, config=None, credencial: str = "", bot_id=None, agentes=(),
                  activa: bool = True) -> Bandeja:  # fmt: skip
    try:
        canales.obtener(canal)
    except canales.CanalDesconocido as error:
        raise ValidationError({"canal": str(error)}) from None
    _revisar_config(config or {})
    if bot_id is not None:
        puente_bot.validar_bot(bot_id)
    personas = _agentes_validos(agentes)
    bandeja = Bandeja.objects.create(nombre=nombre, canal=canal, config=config or {}, credencial=credencial,
                                     bot_id=bot_id, activa=activa)  # fmt: skip
    bandeja.agentes.set(personas)
    registrar(bandeja, usuario, Evento.CREADO, {"nombre": [None, nombre], "canal": [None, canal]}, origen=ORIGEN)
    return bandeja


def editar_bandeja(usuario, bandeja: Bandeja, cambios: dict) -> Bandeja:
    """`cambios` trae solo lo que cambia. El canal no: los ids externos ya guardados son de ese canal."""
    cambios = dict(cambios)
    if "config" in cambios:
        _revisar_config(cambios["config"] or {})
    if cambios.get("bot_id") is not None:
        puente_bot.validar_bot(cambios["bot_id"])
    agentes = cambios.pop("agentes", None)
    bitacora = {c: [getattr(bandeja, c), v] for c, v in cambios.items() if c != "config" and getattr(bandeja, c) != v}
    for campo, valor in cambios.items():
        setattr(bandeja, campo, valor)
    bandeja.save()
    if agentes is not None:
        bandeja.agentes.set(_agentes_validos(agentes))
        bitacora["agentes"] = [None, sorted(agentes)]
    registrar(bandeja, usuario, Evento.CAMPO, bitacora, origen=ORIGEN)
    return bandeja


def _exigir_persona(conversacion: Conversacion, *, por_bot: bool = False) -> None:
    """Se revisa aquí y no en la acción: el mismo envío entra por `bandeja.responder`, por el bot y por los módulos de canal."""
    motivo = canales.de_bandeja(conversacion.bandeja).solo_personas(conversacion)
    if motivo and (por_bot or contexto.actual().es_agente):
        raise ValidationError(motivo, code="solo_personas")


def opciones_de_envio(conversacion: Conversacion) -> dict:
    """Lo que hoy se puede mandar en esta conversación: lo que pinta el formulario de respuesta y lo que lee un agente."""
    canal = canales.de_bandeja(conversacion.bandeja)
    ventana = canal.ventana(conversacion)
    return {
        "capacidades": canal.capacidades.a_dict(),
        "ventana": {
            "abierta": ventana.abierta,
            "cierra_en": ventana.cierra_en.isoformat() if ventana.cierra_en else None,
            "requiere_plantilla": ventana.requiere_plantilla,
        },
        "puede_escribir": ventana.abierta and canal.capacidades.admite(TipoMensaje.TEXTO),
        "puede_adjuntar": ventana.abierta and any(t != TipoMensaje.TEXTO for t in canal.capacidades.tipos),
        "plantillas": canal.plantillas(conversacion.bandeja) if canal.capacidades.plantillas else [],
        "solo_personas": canal.solo_personas(conversacion),
    }


def revisar_envio(conversacion: Conversacion, texto: str = "", *, plantilla=None, revisados=(), por_bot: bool = False) -> str:
    """Valida el saliente contra el canal y devuelve su tipo. CapacidadAusente si el canal no lo admite."""
    _exigir_persona(conversacion, por_bot=por_bot)
    canal = canales.de_bandeja(conversacion.bandeja)
    capacidades = canal.capacidades
    if plantilla is not None and not capacidades.plantillas:
        raise canales.CapacidadAusente("Este canal no maneja plantillas.", code="plantillas")
    if plantilla is None:
        ventana = canal.ventana(conversacion)
        if not ventana.abierta:
            pide = ": manda una plantilla." if ventana.requiere_plantilla else "."
            raise ValidationError(f"La ventana de respuesta está cerrada{pide}", code="ventana")
    if texto and plantilla is None:
        if not capacidades.admite(TipoMensaje.TEXTO):
            raise canales.CapacidadAusente("Este canal no manda texto.", code="texto")
        limite = capacidades.limite_de(TipoMensaje.TEXTO)
        if limite is not None and len(texto) > limite:
            raise ValidationError({"texto": f"Este canal admite hasta {limite} caracteres."})
    if len(revisados) > capacidades.adjuntos_por_mensaje:
        raise canales.CapacidadAusente(f"Este canal admite {capacidades.adjuntos_por_mensaje} adjuntos por mensaje.",
                                       code="adjuntos")  # fmt: skip
    for revisado in revisados:
        tipo = salida.tipo_de_mime(revisado.mime)
        if not capacidades.admite(tipo):
            raise canales.CapacidadAusente(f"Este canal no manda archivos de tipo {tipo}.", code="tipo")
        limite = capacidades.limite_de(tipo)
        if limite is not None and revisado.tamano > limite:
            raise ValidationError({"archivos": f"«{revisado.nombre}» pasa del límite del canal ({limite} bytes)."})
    if plantilla is not None:
        return TipoMensaje.PLANTILLA
    return salida.tipo_de_mime(revisados[0].mime) if revisados else TipoMensaje.TEXTO


def _bloquear(conversacion: Conversacion) -> Conversacion:
    return bloquear(Conversacion.objects.all()).select_related("bandeja", "identidad").get(pk=conversacion.pk)


@_en_transaccion
def responder(usuario, conversacion: Conversacion, texto: str = "", *, archivos=(), plantilla=None,
              id_respuesta_a: str = "") -> Mensaje:  # fmt: skip
    """Un saliente de una persona o un agente. Se revisa todo antes de escribir: un adjunto rechazado no deja nada. Quien
    responde se queda con lo que nadie atiende y el bot se calla; lo que atiende otro sigue siendo de ese otro."""
    texto, archivos = texto.strip(), list(archivos)
    if not (texto or archivos or plantilla):
        raise ValidationError({"texto": "Escribe un mensaje, adjunta un archivo o elige una plantilla."})
    conversacion = _bloquear(conversacion)
    capacidades = canales.de_bandeja(conversacion.bandeja).capacidades
    if id_respuesta_a and not capacidades.responder_a:
        raise canales.CapacidadAusente("Este canal no responde a un mensaje en particular.", code="responder_a")
    tipo = revisar_envio(conversacion, texto, plantilla=plantilla, revisados=[adjuntos.revisar(a) for a in archivos])
    conversacion.con_bot = False
    conversacion.sin_leer = 0
    if conversacion.asignado_a_id is None:
        conversacion.asignado_a = usuario
    if conversacion.estado == EstadoConversacion.RESUELTA:
        conversacion.estado = EstadoConversacion.ABIERTA
    conversacion.save(update_fields=["con_bot", "sin_leer", "asignado_a", "estado"])
    puente_bot.al_responder(usuario, conversacion, texto or "[Adjunto o plantilla]")
    mensaje = salida.crear_saliente(conversacion, cuerpo=texto, tipo=tipo, usuario=usuario, plantilla=plantilla,
                                    id_respuesta_a=id_respuesta_a)  # fmt: skip
    if archivos:
        adjuntos.subir_varios(mensaje, archivos, usuario)
    return mensaje


@_en_transaccion
def iniciar(usuario, bandeja: Bandeja, id_externo: str, *, texto: str = "", plantilla=None, nombre: str = "",
            contacto=None) -> Mensaje:  # fmt: skip
    """Escribirle primero a alguien, en el canal que lo permite. El canal normaliza `id_externo` como lo haría su webhook,
    para que la respuesta caiga en esta misma conversación."""
    canal = canales.de_bandeja(bandeja)
    if not canal.capacidades.iniciar_conversacion:
        raise canales.CapacidadAusente("Este canal no puede iniciar conversaciones.", code="iniciar_conversacion")
    id_externo = canal.normalizar_identidad(id_externo or "", bandeja)
    if not id_externo:
        raise ValidationError({"id_externo": "Falta a quién escribirle."})
    identidad, creada = IdentidadDeCanal.objects.get_or_create(
        bandeja=bandeja, id_externo=id_externo, defaults={"nombre_visible": nombre[:200], "contacto": contacto}
    )
    if not creada and contacto is not None and identidad.contacto_id is None:
        identidad.contacto = contacto
        identidad.save(update_fields=["contacto"])
    conversacion, _ = Conversacion.objects.get_or_create(identidad=identidad, hilo_externo="", defaults={"bandeja": bandeja})
    return responder(usuario, conversacion, texto, plantilla=plantilla)


def anotar(usuario, conversacion: Conversacion, texto: str) -> Mensaje:
    """Nota interna: no sale al canal."""
    texto = texto.strip()
    if not texto:
        raise ValidationError({"texto": "La nota está vacía."})
    mensaje = Mensaje.objects.create(bandeja_id=conversacion.bandeja_id, conversacion=conversacion,
                                     direccion=Direccion.NOTA, cuerpo=texto, enviado_por=usuario)  # fmt: skip
    Cambio.anotar(conversacion, "mensaje")
    return mensaje


def agentes_de(bandeja: Bandeja):
    """Las personas a las que se le puede asignar una conversación de esta bandeja."""
    servicio = CuentaDeServicio.objects.values("usuario_id")
    return bandeja.agentes.filter(is_active=True).exclude(pk__in=servicio).order_by("username", "pk")


def _bitacora_asignacion(usuario, conversacion, antes, destino) -> None:
    registrar(conversacion, usuario, Evento.CAMPO, {
        "asignado_a": [antes.get_username() if antes else None, destino.get_username() if destino else None]
    }, origen=ORIGEN)  # fmt: skip
    Cambio.anotar(conversacion, "asignacion")


@_en_transaccion
def asignar(usuario, conversacion: Conversacion, destino) -> Conversacion:
    """`destino` None la deja sin asignar. A una persona: el bot se calla."""
    conversacion = _bloquear(conversacion)
    if destino is not None and not (
        agentes_de(conversacion.bandeja).filter(pk=destino.pk).exists() and permisos.puede(destino, EDITAR)
    ):
        raise ValidationError({"usuario_id": "Esa persona no atiende esta bandeja."})
    antes = conversacion.asignado_a
    conversacion.asignado_a = destino
    if destino is not None:
        conversacion.con_bot = False
    conversacion.save(update_fields=["asignado_a", "con_bot"])
    if destino is not None:
        puente_bot.al_tomar(destino, conversacion)
    _bitacora_asignacion(usuario, conversacion, antes, destino)
    return conversacion


@_en_transaccion
def tomar(usuario, conversacion: Conversacion) -> Conversacion:
    """Se la asigna quien la toma; ya la ve, así que no hace falta revisar la lista de agentes. El bot deja de contestar."""
    conversacion = _bloquear(conversacion)
    antes = conversacion.asignado_a
    conversacion.asignado_a, conversacion.con_bot = usuario, False
    conversacion.save(update_fields=["asignado_a", "con_bot"])
    puente_bot.al_tomar(usuario, conversacion)
    _bitacora_asignacion(usuario, conversacion, antes, usuario)
    return conversacion


@_en_transaccion
def devolver_al_bot(usuario, conversacion: Conversacion) -> Conversacion:
    conversacion = _bloquear(conversacion)
    if motivo := canales.de_bandeja(conversacion.bandeja).solo_personas(conversacion):
        raise ValidationError(motivo, code="solo_personas")
    if not entrada.bot_vigente(conversacion.bandeja):
        raise ValidationError("Esta bandeja no tiene un bot activo.")
    if conversacion.estado == EstadoConversacion.RESUELTA:
        raise ValidationError("La conversación está resuelta.")
    puente_bot.al_devolver(usuario, conversacion)
    conversacion.con_bot, conversacion.asignado_a = True, None
    conversacion.save(update_fields=["con_bot", "asignado_a"])
    registrar(conversacion, usuario, Evento.CAMPO, {"con_bot": [False, True]}, origen=ORIGEN)
    Cambio.anotar(conversacion, "asignacion")
    return conversacion


@_en_transaccion
def cambiar_estado(usuario, conversacion: Conversacion, estado: str) -> Conversacion:
    conversacion = _bloquear(conversacion)
    antes = conversacion.estado
    if antes == estado:
        return conversacion
    conversacion.estado = estado
    if estado == EstadoConversacion.RESUELTA:
        puente_bot.al_resolver(usuario, conversacion)
        conversacion.con_bot = False
    conversacion.save(update_fields=["estado", "con_bot"])
    registrar(conversacion, usuario, Evento.ESTADO, {"estado": [antes, estado]}, estado=estado, origen=ORIGEN)
    Cambio.anotar(conversacion, "estado")
    return conversacion


def marcar_leida(usuario, conversacion: Conversacion) -> Conversacion:
    Conversacion.objects.filter(pk=conversacion.pk).update(sin_leer=0)
    conversacion.sin_leer = 0
    Cambio.anotar(conversacion, "leida")
    return conversacion


def ligar_contacto(usuario, identidad: IdentidadDeCanal, contacto) -> IdentidadDeCanal:
    """`contacto` None la desliga."""
    if contacto is not None and (motivo := canales.de_bandeja(identidad.bandeja).sin_verificar(identidad)):
        raise ValidationError(motivo, code="sin_verificar")
    antes = identidad.contacto_id
    identidad.contacto = contacto
    identidad.save(update_fields=["contacto"])
    registrar(identidad, usuario, Evento.CAMPO, {"contacto": [antes, contacto.pk if contacto else None]}, origen=ORIGEN)
    for conversacion in identidad.conversaciones.all():
        Cambio.anotar(conversacion, "identidad")
    return identidad


def reintentar(usuario, mensaje: Mensaje) -> Mensaje:
    """Otra tanda de intentos para un saliente fallido. Es el único regreso de estado, y es de una persona, no de un
    acuse: el id externo viejo se olvida y la `clave_envio` se rota, así que un acuse tardío de ese envío (Meta reintenta
    webhooks por horas) ya no lo liga por clave ni lo mueve."""
    if mensaje.direccion != Direccion.SALIENTE or mensaje.estado != EstadoEntrega.FALLIDO:
        raise ValidationError("Solo se reintenta un mensaje saliente que falló.")
    _exigir_persona(mensaje.conversacion)
    # Condicionado a FALLIDO en la base: con un doble clic, el segundo leyó «fallido» en memoria y, sin la condición,
    # le quitaría el reclamo al envío que el primero ya echó a andar y saldría dos veces.
    cambiados = Mensaje.objects.filter(pk=mensaje.pk, estado=EstadoEntrega.FALLIDO).update(
        estado=EstadoEntrega.EN_COLA, error="", intentos=0, id_externo=None, proximo_intento=timezone.now(),
        enviando_desde=None, clave_envio=uuid.uuid4(),
    )  # fmt: skip
    mensaje.refresh_from_db()
    if not cambiados:
        return mensaje
    salida.refrescar_saliente(mensaje.conversacion_id)
    Cambio.anotar(mensaje.conversacion, "estado_mensaje")
    salida.programar_envio(mensaje)
    return mensaje


def reprocesar_evento(usuario, evento: EventoEntrante) -> EventoEntrante:
    """Otra oportunidad a un evento atascado. No duplica: `Mensaje` es único por id externo."""
    if evento.procesado_en is not None:
        raise ValidationError("Ese evento ya se procesó.")
    EventoEntrante.objects.filter(pk=evento.pk).update(intentos=0, proximo_intento=timezone.now(), error="")
    evento.refresh_from_db()
    pk = evento.pk
    transaction.on_commit(lambda: entrada.programar(pk), robust=True, using=_base())
    return evento


def suscribir_push(usuario, *, endpoint: str, p256dh: str, auth: str) -> SuscripcionPush:
    """Un endpoint es de un navegador: si cambia de cuenta, la suscripción se muda con él. Uno que apunta a un host
    local o a una IP que no es pública se rechaza aquí (push.problemas_de_endpoint)."""
    problemas = push.problemas_de_endpoint(endpoint)
    if problemas:
        raise ValidationError({"endpoint": " ".join(problemas)})
    suscripcion, _ = SuscripcionPush.objects.update_or_create(
        endpoint=endpoint, defaults={"usuario": usuario, "p256dh": p256dh, "auth": auth}
    )
    return suscripcion


def quitar_push(usuario, endpoint: str) -> int:
    return SuscripcionPush.objects.filter(usuario=usuario, endpoint=endpoint).delete()[0]
