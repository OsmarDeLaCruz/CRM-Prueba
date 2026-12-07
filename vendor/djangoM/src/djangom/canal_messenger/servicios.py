"""Lo propio de Messenger que una persona o un agente dispara. Responder texto sigue siendo de `bandeja`: aquí está conectar la
Página, las plantillas, HUMAN_AGENT y saber de quién es el hilo. Toda función pública tiene su acción."""

from functools import partial

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from djangom.adjuntos import servicios as adjuntos
from djangom.auditoria import Evento, registrar
from djangom.bandeja import canales, salida
from djangom.bandeja import servicios as bandeja_servicios
from djangom.bandeja.models import AdjuntoDeMensaje, Bandeja, Conversacion, EstadoAdjunto, Mensaje, TipoMensaje, base
from djangom.candados import bloquear
from djangom.meta import enrutador, graph, tokens
from djangom.meta.models import CuentaMeta

from . import agente_humano as reglas_humano
from . import hilos, plantillas, ruteo
from .apps import OBJETO

ORIGEN = "canal_messenger"
CAMPOS_WEBHOOK = ("messages", "message_echoes", "message_deliveries", "message_reads", "messaging_postbacks",
                  "messaging_handovers", "standby")  # fmt: skip


def exigir_canal(bandeja: Bandeja) -> None:
    if bandeja.canal != plantillas.SLUG:
        raise ValidationError("Esa bandeja no es de Messenger.")


def conectar(usuario, bandeja: Bandeja, *, page_id: str, cuenta: str, agente_humano: bool = False) -> Bandeja:
    """Liga la bandeja a su Página y su token. Lo que llegó antes para esa Página entra ahora. `agente_humano`: la app ya tiene
    ese permiso de Meta. META_APP_ID es obligatorio porque distingue los ecos propios de los ajenos."""
    exigir_canal(bandeja)
    if not hilos.app_propia():
        raise ValidationError("Falta DJANGOM['META_APP_ID'].")
    if not CuentaMeta.objects.filter(clave=cuenta).exists():
        raise ValidationError({"cuenta": "No hay una cuenta de Meta con esa clave."})
    if ruteo.bandeja_de_pagina(page_id) not in (None, bandeja):
        raise ValidationError({"page_id": "Esa Página ya está en otra bandeja activa."})
    bandeja.config = {**bandeja.config, "page_id": page_id, "agente_humano": agente_humano}
    bandeja.credencial = cuenta
    bandeja.save(update_fields=["config", "credencial"])
    registrar(bandeja, usuario, Evento.CAMPO, {"page_id": [None, page_id], "agente_humano": [None, agente_humano],
                                               "credencial": [None, cuenta]}, origen=ORIGEN)  # fmt: skip
    transaction.on_commit(partial(enrutador.reenrutar_sin_destino, OBJETO), robust=True, using=base())
    return bandeja


def suscribir(usuario, bandeja: Bandeja) -> dict:
    """Suscribe la Página a lo que este canal lee. Sin esto, Meta no manda nada aunque el webhook de la app esté bien. Un token
    inválido se contesta, no se lanza: una excepción desharía la marca de reautorizar junto con la transacción de la acción."""
    exigir_canal(bandeja)
    pagina = plantillas.pagina_de(bandeja)
    if not pagina:
        raise ValidationError("La bandeja no tiene `page_id`.")
    cuenta = tokens.cuenta_de(bandeja.credencial)
    try:
        tokens.graph_de(cuenta).pedir("POST", f"{pagina}/subscribed_apps", idempotente=True,
                                      params={"subscribed_fields": ",".join(CAMPOS_WEBHOOK)})  # fmt: skip
    except graph.TokenInvalido as error:
        tokens.marcar_invalido(cuenta, error)
        return {"ok": False, "error": str(error)}
    return {"ok": True, "page_id": pagina, "campos": list(CAMPOS_WEBHOOK)}


def sincronizar_plantillas(usuario, bandeja: Bandeja) -> dict:
    exigir_canal(bandeja)
    return plantillas.sincronizar(bandeja)


def enviar_plantilla(usuario, conversacion: Conversacion, nombre: str, idioma: str = "", variables=None) -> Mensaje:
    """Una utility aprobada. Lo que cabe sin ventana, también para un bot. Un hilo ajeno no se pelea ni con plantilla."""
    exigir_canal(conversacion.bandeja)
    if hilos.ajeno(conversacion):
        raise ValidationError("Otra app tiene este hilo.")
    fila = plantillas.elegir(conversacion.bandeja, nombre, idioma)
    _, texto = plantillas.armar(fila, variables)
    return bandeja_servicios.responder(usuario, conversacion, texto, plantilla={
        "nombre": fila.nombre, "idioma": fila.idioma, "variables": dict(variables or {}),
    })  # fmt: skip


def responder_como_persona(usuario, conversacion: Conversacion, texto: str = "", *, archivos=(),
                           id_respuesta_a: str = "") -> Mensaje:  # fmt: skip
    """Una persona responde a mano con la ventana cerrada, dentro del plazo de HUMAN_AGENT.

    `plantilla` es lo único que deja pasar a `bandeja.revisar_envio` con la ventana cerrada. Un agente no puede poner
    `etiqueta` por `bandeja.responder`, porque su entrada solo admite nombre, idioma y variables; y el canal lo vuelve a
    revisar al enviar."""
    exigir_canal(conversacion.bandeja)
    if motivo := reglas_humano.por_que_no_quien(usuario):
        raise ValidationError(motivo, code="agente_humano")
    limite = canales.de_bandeja(conversacion.bandeja).capacidades.limite_de(TipoMensaje.TEXTO)
    if limite is not None and len(texto.strip()) > limite:
        raise ValidationError({"texto": f"Este canal admite hasta {limite} caracteres."})
    archivos = list(archivos)
    with transaction.atomic(using=base()):
        conversacion = bloquear(Conversacion.objects.all()).select_related("bandeja").get(pk=conversacion.pk)
        if motivo := reglas_humano.por_que_no(conversacion):
            raise ValidationError(motivo, code="agente_humano")
        tipo = salida.tipo_de_mime(adjuntos.revisar(archivos[0]).mime) if archivos else TipoMensaje.TEXTO
        mensaje = bandeja_servicios.responder(usuario, conversacion, texto, archivos=archivos, id_respuesta_a=id_respuesta_a,
                                              plantilla={"etiqueta": reglas_humano.ETIQUETA})  # fmt: skip
        Mensaje.objects.filter(pk=mensaje.pk).update(tipo=tipo)
        mensaje.tipo = tipo
        registrar(conversacion, usuario, Evento.CAMPO, {"etiqueta": [None, reglas_humano.ETIQUETA], "mensaje": [None, mensaje.pk]},
                  origen=ORIGEN)  # fmt: skip
    return mensaje


def estado(conversacion: Conversacion) -> dict:
    """Lo que hoy se puede hacer aquí, además de lo que dice `bandeja.opciones_de_envio`."""
    exigir_canal(conversacion.bandeja)
    ventana = canales.de_bandeja(conversacion.bandeja).ventana(conversacion)
    plazo = reglas_humano.plazo_de(conversacion)
    motivo = reglas_humano.por_que_no(conversacion)
    return {
        "ventana_abierta": ventana.abierta,
        "hilo": hilos.de_quien(conversacion),
        "agente_humano": {"solo_personas": True, "disponible": not motivo, "motivo": motivo,
                          "vence_en": plazo.isoformat() if plazo else None},
    }  # fmt: skip


def revisar_hilo(usuario, conversacion: Conversacion) -> dict:
    """Pregunta a Meta de quién es el hilo. Sirve cuando otra app lo soltó sin avisar: `release` no manda webhook. Si no contesta
    `app_id`, el hilo es de alguien más y Meta no dice de quién; sin datos está libre. Un token inválido se contesta sin cambiar
    lo sabido del hilo, igual que en `suscribir`."""
    exigir_canal(conversacion.bandeja)
    bandeja = conversacion.bandeja
    cuenta = tokens.cuenta_de(bandeja.credencial)
    psid = conversacion.identidad.id_externo
    try:
        datos = tokens.graph_de(cuenta).pedir("GET", f"{plantillas.pagina_de(bandeja)}/thread_owner", params={"recipient": psid})
    except graph.TokenInvalido as error:
        tokens.marcar_invalido(cuenta, error)
        return {"ok": False, "error": str(error), **hilos.de_quien(conversacion)}
    filas = datos.get("data") or []
    dueno = (filas[0].get("thread_owner") or {}) if filas else {}
    app_id = str(dueno.get("app_id") or "")
    hilos.marcar(conversacion, es_ajeno=bool(dueno) and app_id != hilos.app_propia(), app_id=app_id, momento=timezone.now())
    return {"ok": True, **hilos.de_quien(conversacion)}


def redescargar_adjunto(usuario, fila: AdjuntoDeMensaje) -> AdjuntoDeMensaje:
    """Otra tanda para un medio cuya descarga se agotó. Si su enlace ya caducó, fallará igual: no se puede pedir otro."""
    exigir_canal(fila.mensaje.bandeja)
    if fila.estado != EstadoAdjunto.FALLIDO:
        raise ValidationError("Solo se vuelve a bajar un adjunto cuya descarga falló.")
    AdjuntoDeMensaje.objects.filter(pk=fila.pk).update(estado=EstadoAdjunto.PENDIENTE, intentos=0, error="")
    fila.refresh_from_db()
    transaction.on_commit(partial(salida.programar_adjuntos, fila.mensaje_id), robust=True, using=base())
    return fila
