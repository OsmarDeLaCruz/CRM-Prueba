"""HUMAN_AGENT: una persona responde a mano, fuera de la ventana y dentro de los 7 días que Meta da desde el último mensaje de
la persona. Las reglas viven aquí porque valen dos veces: al pedirlo y al salir de la cola, que puede ser mucho después."""

from datetime import datetime, timedelta

from django.utils import timezone

from djangom import contexto
from djangom.bandeja import canales

from . import hilos

ETIQUETA = "HUMAN_AGENT"
DIAS = 7


def plazo_de(conversacion) -> datetime | None:
    entrante = conversacion.ultimo_entrante_en
    return entrante + timedelta(days=DIAS) if entrante else None


def por_que_no_quien(usuario) -> str:
    """Motivo si quien lo pide no es una persona en su pantalla. Una cuenta de persona puede estar en manos de un agente por
    MCP, REST o CLI: la cuenta no basta para saber que responde alguien a mano."""
    ctx = contexto.actual()
    if ctx.es_agente:
        return f"HUMAN_AGENT es solo para una persona que responde a mano; esta llamada entró por «{ctx.via}»."
    if usuario is None or not getattr(usuario, "is_authenticated", False):
        return "HUMAN_AGENT necesita a la persona que responde."
    return ""


def por_que_no(conversacion) -> str:
    """Motivo si esta conversación no admite la etiqueta; vacío si la admite."""
    if not conversacion.bandeja.config.get("agente_humano"):
        return "Esta bandeja no tiene habilitado HUMAN_AGENT: es un permiso que se pide a Meta en el panel de la app."
    if hilos.ajeno(conversacion):
        return "Otra app tiene este hilo."
    plazo = plazo_de(conversacion)
    if plazo is None:
        return "Esta persona no ha escrito todavía."
    if canales.de_bandeja(conversacion.bandeja).ventana(conversacion).abierta:
        return "La ventana sigue abierta: no hace falta la etiqueta."
    if plazo <= timezone.now():
        return f"Pasaron los {DIAS} días de HUMAN_AGENT: solo cabe una plantilla."
    return ""
