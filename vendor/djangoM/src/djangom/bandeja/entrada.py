"""Lo que entra de un canal: guardar el crudo, responder y procesar después. Cada paso se puede repetir sin duplicar:
el evento es único por (bandeja, id_evento), la identidad por (bandeja, id externo), el mensaje también."""

import logging
from datetime import timedelta
from functools import partial

from django.contrib.contenttypes.models import ContentType
from django.db import IntegrityError, transaction
from django.db.models import F
from django.utils import timezone
from django.utils.module_loading import import_string

from djangom.acciones.models import Evento
from djangom.candados import bloquear
from djangom.conf import ajuste
from djangom.contactos.models import Contacto
from djangom.texto import telefono_con_pais

from . import canales, colas, puente_bot, push, salida
from .models import (
    AcuseAdelantado,
    AdjuntoDeMensaje,
    Bandeja,
    Cambio,
    Conversacion,
    Direccion,
    EstadoConversacion,
    EventoEntrante,
    IdentidadDeCanal,
    Mensaje,
    TipoMensaje,
    base,
)

log = logging.getLogger(__name__)

EVENTO_MENSAJE = "bandeja.mensaje_recibido"
ESPERA_BASE = 60
ESPERA_TOPE = 3600


def recibir(bandeja: Bandeja, id_evento: str, crudo: bytes) -> tuple[EventoEntrante, bool]:
    """Guarda el evento ya verificado y programa su proceso. (evento, False) si ya estaba: un reenvío no hace nada."""
    id_evento = id_evento[:255]
    try:
        with transaction.atomic(using=base()):
            evento = EventoEntrante.objects.create(bandeja=bandeja, id_evento=id_evento, crudo=crudo)
    except IntegrityError:
        return EventoEntrante.objects.get(bandeja=bandeja, id_evento=id_evento), False
    transaction.on_commit(partial(programar, evento.pk), robust=True, using=base())
    return evento, True


def programar(evento_id: int) -> None:
    from . import tareas

    colas.despachar(tareas.encolar_evento, evento_id, en_el_momento=partial(procesar, evento_id))


def procesar(evento_id: int) -> bool:
    """Procesa el evento una vez. True si quedó procesado. Una falla no se propaga: queda anotada y `barrer` reintenta,
    porque el crudo ya está a salvo y el canal ya recibió su 200."""
    try:
        with transaction.atomic(using=base()):
            evento = (
                bloquear(EventoEntrante.objects.all())
                .filter(pk=evento_id, procesado_en__isnull=True)
                .select_related("bandeja")
                .first()
            )
            if evento is None:
                return False
            canal = canales.de_bandeja(evento.bandeja)
            for item in canal.normalizar(canal.decodificar(bytes(evento.crudo)), evento.bandeja):
                if isinstance(item, canales.EntranteNormalizado):
                    aplicar_entrante(evento.bandeja, item, evento)
                elif isinstance(item, canales.EstadoNormalizado):
                    aplicar_estado(evento.bandeja, item)
                else:
                    raise TypeError(f"normalizar devolvió {type(item).__name__}.")
            evento.procesado_en = timezone.now()
            evento.proximo_intento = None
            evento.error = ""
            evento.save(update_fields=["procesado_en", "proximo_intento", "error"])
        return True
    except Exception as error:
        log.exception("No se pudo procesar el evento entrante %s", evento_id)
        intentos = (EventoEntrante.objects.filter(pk=evento_id).values_list("intentos", flat=True).first() or 0) + 1
        espera = min(ESPERA_BASE * 2 ** (intentos - 1), ESPERA_TOPE)
        EventoEntrante.objects.filter(pk=evento_id).update(
            intentos=F("intentos") + 1, error=str(error)[:2000], proximo_intento=timezone.now() + timedelta(seconds=espera)
        )
        return False


def empatar(identidad: IdentidadDeCanal) -> Contacto | None:
    """El contacto de la identidad, si hay exactamente uno. Con dos o más no se adivina: lo liga una persona.
    DJANGOM["BANDEJA_EMPATAR"] (función o ruta punteada) reemplaza la regla."""
    propia = ajuste("BANDEJA_EMPATAR", None)
    if propia:
        funcion = import_string(propia) if isinstance(propia, str) else propia
        return funcion(identidad)
    activos = Contacto.objects.filter(activo=True)
    for filtro in ({"telefono": identidad.telefono}, {"correo__iexact": identidad.correo}):
        if not next(iter(filtro.values())):
            continue
        hallados = list(activos.filter(**filtro)[:2])
        if len(hallados) == 1:
            return hallados[0]
    return None


def _obtener_o_crear(modelo, llave: dict, valores: dict):
    """get_or_create con su propio punto de rescate: dos webhooks de la misma persona a la vez chocan en la restricción,
    y el perdedor toma lo que creó el otro."""
    fila = modelo.objects.filter(**llave).first()
    if fila is not None:
        return fila, False
    try:
        with transaction.atomic(using=base()):
            return modelo.objects.create(**llave, **valores), True
    except IntegrityError:
        return modelo.objects.get(**llave), False


def _identidad(bandeja: Bandeja, item: canales.EntranteNormalizado) -> IdentidadDeCanal:
    telefono = (telefono_con_pais(item.telefono) if item.telefono else "")[:20]
    nombre, correo = item.nombre[:200], item.correo[:254]
    identidad, creada = _obtener_o_crear(
        IdentidadDeCanal, {"bandeja": bandeja, "id_externo": item.id_identidad[:255]},
        {"nombre_visible": nombre, "telefono": telefono, "correo": correo},
    )  # fmt: skip
    cambios = {}
    if not creada:
        if nombre and nombre != identidad.nombre_visible:
            cambios["nombre_visible"] = nombre
        if telefono and not identidad.telefono:
            cambios["telefono"] = telefono
        if correo and not identidad.correo:
            cambios["correo"] = correo
        for campo, valor in cambios.items():
            setattr(identidad, campo, valor)
        if cambios:
            identidad.save(update_fields=list(cambios))
    por_empatar = identidad.contacto_id is None and (creada or {"telefono", "correo"} & set(cambios))
    if por_empatar and not canales.de_bandeja(bandeja).sin_verificar(identidad):
        contacto = empatar(identidad)
        if contacto is not None:
            identidad.contacto = contacto
            identidad.save(update_fields=["contacto"])
    return identidad


def bot_vigente(bandeja: Bandeja) -> bool:
    return bandeja.bot_id is not None and puente_bot.bot_activo(bandeja.bot_id)


def aplicar_entrante(bandeja: Bandeja, item: canales.EntranteNormalizado, evento=None) -> Mensaje | None:
    """El mensaje nuevo, con todos sus efectos en la transacción de quien llama; None si ya existía."""
    if not item.id_externo or not item.id_identidad:
        raise ValueError("Un entrante necesita id_externo e id_identidad.")
    id_externo, hilo = item.id_externo[:255], item.hilo[:255]
    if Mensaje.objects.filter(bandeja=bandeja, id_externo=id_externo).exists():
        return None
    identidad = _identidad(bandeja, item)
    _obtener_o_crear(Conversacion, {"identidad": identidad, "hilo_externo": hilo},
                     {"bandeja": bandeja, "con_bot": bot_vigente(bandeja)})  # fmt: skip
    # El candado ordena los mensajes de una misma conversación entre procesos.
    conversacion = Conversacion.objects.select_for_update().get(identidad=identidad, hilo_externo=hilo)
    canal = canales.de_bandeja(bandeja)
    automatizable = bot_vigente(bandeja) and not canal.solo_personas(conversacion)
    ahora, momento = timezone.now(), item.momento or timezone.now()
    tipo = item.tipo if item.tipo in TipoMensaje.values else TipoMensaje.OTRO
    try:
        with transaction.atomic(using=base()):
            mensaje = Mensaje.objects.create(
                bandeja=bandeja, conversacion=conversacion, direccion=Direccion.ENTRANTE, tipo=tipo,
                cuerpo=item.cuerpo.replace("\x00", ""), id_externo=id_externo,
                id_respuesta_a=item.id_respuesta_a[:255], contaminado=True, evento=evento, momento=momento,
            )  # fmt: skip
    except IntegrityError:
        return None
    if conversacion.estado == EstadoConversacion.RESUELTA and automatizable:
        conversacion.con_bot, conversacion.asignado_a = True, None
    elif conversacion.con_bot and not automatizable:
        conversacion.con_bot = False  # lo pausaron o se lo quitaron a la bandeja: ahora contesta una persona
    conversacion.estado = EstadoConversacion.ABIERTA
    conversacion.sin_leer += 1
    conversacion.ultimo_entrante_en = max(conversacion.ultimo_entrante_en or momento, momento)
    conversacion.ultima_actividad_en = ahora
    conversacion.save(update_fields=["estado", "con_bot", "asignado_a", "sin_leer", "ultimo_entrante_en",
                                     "ultima_actividad_en"])  # fmt: skip
    for adjunto in item.adjuntos:
        AdjuntoDeMensaje.objects.create(
            mensaje=mensaje, id_externo=adjunto.id_externo[:255], url_externa=adjunto.url, nombre=adjunto.nombre[:255],
            mime=adjunto.mime[:100],
        )  # fmt: skip
    Cambio.anotar(conversacion, "mensaje")
    if not canal.sin_verificar(identidad):
        _publicar(bandeja, conversacion, identidad, mensaje)
    if item.adjuntos:
        transaction.on_commit(partial(salida.programar_adjuntos, mensaje.pk), robust=True, using=base())
    puente_bot.entregar(conversacion, mensaje)
    if not conversacion.con_bot:
        transaction.on_commit(partial(push.avisar, mensaje.pk), robust=True, using=base())
    return mensaje


def _publicar(bandeja, conversacion, identidad, mensaje) -> None:
    """El evento que leen las reglas de disparador «mensaje». `contaminado` hace que corran marcadas aunque la regla sea
    de evento con patrón («bandeja.*»)."""
    Evento.objects.create(
        nombre=EVENTO_MENSAJE, content_type=ContentType.objects.get_for_model(Conversacion),
        object_id=str(conversacion.pk),
        datos={"accion": None, "contaminado": True, "salida": {
            "bandeja": bandeja.pk, "canal": bandeja.canal, "bot": bandeja.bot_id, "con_bot": conversacion.con_bot,
            "conversacion": conversacion.pk, "mensaje": mensaje.pk, "identidad": identidad.pk,
            "contacto": identidad.contacto_id, "origen": bandeja.canal, "estado": conversacion.estado,
            "tipo": mensaje.tipo, "texto": mensaje.cuerpo,
        }},
    )  # fmt: skip


def aplicar_estado(bandeja: Bandeja, item: canales.EstadoNormalizado) -> None:
    id_externo = item.id_externo[:255]
    mensaje = Mensaje.objects.filter(bandeja=bandeja, id_externo=id_externo).first()
    if mensaje is None:
        AcuseAdelantado.objects.get_or_create(
            bandeja=bandeja, id_externo=id_externo, estado=item.estado, defaults={"error": item.error[:2000]}
        )
        return
    salida.avanzar(mensaje, item.estado, error=item.error)
