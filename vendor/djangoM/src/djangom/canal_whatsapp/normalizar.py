"""Del payload de `messages` a lo que entiende la bandeja. La forma está citada en el docstring del paquete. Cada campo es
opcional para este código: Meta agrega y omite propiedades por versión y por adopción de nombres de usuario."""

import logging
import uuid
from datetime import UTC, datetime

from djangom.bandeja import canales
from djangom.bandeja.models import Direccion, EstadoEntrega, Mensaje, TipoMensaje

from . import identidades

log = logging.getLogger(__name__)

ESTADOS = {
    "sent": EstadoEntrega.ENVIADO,
    "delivered": EstadoEntrega.ENTREGADO,
    "read": EstadoEntrega.LEIDO,
    "played": EstadoEntrega.LEIDO,
    "failed": EstadoEntrega.FALLIDO,
}
MEDIOS = {
    "image": TipoMensaje.IMAGEN,
    "video": TipoMensaje.VIDEO,
    "audio": TipoMensaje.AUDIO,
    "document": TipoMensaje.DOCUMENTO,
    "sticker": TipoMensaje.IMAGEN,
}


def _momento(valor) -> datetime | None:
    try:
        return datetime.fromtimestamp(int(valor), tz=UTC)
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _nombre_archivo(nombre: str) -> str:
    """Lo escribe el tercero: sin ruta."""
    return (nombre or "").replace("\\", "/").rsplit("/", 1)[-1]


def _contacto_de(contactos: list, mensaje: dict) -> dict:
    """El bloque `contacts` de quien manda. Con más de un mensaje en el lote, se empata por sus ids."""
    for contacto in contactos:
        ids = {contacto.get("user_id"), contacto.get("wa_id")} - {None, ""}
        if ids & {mensaje.get("from_user_id"), mensaje.get("from")}:
            return contacto
    return contactos[0] if len(contactos) == 1 else {}


def _texto_de(mensaje: dict, tipo: str) -> str:
    """Lo legible de cada tipo. Los que no tienen tipo propio en la bandeja llegan como texto para una persona."""
    bloque = mensaje.get(tipo)
    bloque = bloque if isinstance(bloque, dict) else {}
    if tipo == "text":
        return bloque.get("body") or ""
    if tipo in MEDIOS:
        return bloque.get("caption") or ""
    if tipo == "button":
        return bloque.get("text") or ""
    if tipo == "interactive":
        respuesta = bloque.get("button_reply") or bloque.get("list_reply") or {}
        return respuesta.get("title") or ""
    if tipo == "reaction":
        return bloque.get("emoji") or ""
    if tipo == "location":
        lugar = " ".join(filter(None, [bloque.get("name"), bloque.get("address")]))
        return f"Ubicación: {bloque.get('latitude')}, {bloque.get('longitude')} {lugar}".strip()
    if tipo == "contacts":
        nombres = [(c.get("name") or {}).get("formatted_name") or "" for c in mensaje.get("contacts") or []]
        return "Contacto: " + ", ".join(filter(None, nombres))
    errores = mensaje.get("errors") or []
    if errores:
        return f"[Mensaje que no se pudo leer: {errores[0].get('title') or errores[0].get('code')}]"
    return f"[Mensaje de tipo {tipo}]"


def _entrante(mensaje: dict, contactos: list, bandeja) -> canales.EntranteNormalizado | None:
    contacto = _contacto_de(contactos, mensaje)
    user_id = mensaje.get("from_user_id") or contacto.get("user_id") or ""
    wa_id = contacto.get("wa_id") or mensaje.get("from") or ""
    if not mensaje.get("id") or not (user_id or wa_id):
        log.warning("WhatsApp: mensaje sin id o sin remitente en la bandeja %s", bandeja.pk)
        return None
    tipo_wa = mensaje.get("type") or ""
    adjuntos = ()
    if tipo_wa in MEDIOS:
        medio = mensaje.get(tipo_wa) or {}
        if medio.get("id"):
            # Sin la URL del webhook: caduca a los 5 minutos y el medio se baja siempre con un enlace recién pedido.
            adjuntos = (canales.AdjuntoEntrante(id_externo=str(medio["id"]), nombre=_nombre_archivo(medio.get("filename")),
                                                mime=medio.get("mime_type") or ""),)  # fmt: skip
    tipo = TipoMensaje.TEXTO if tipo_wa in ("text", "button", "interactive") else MEDIOS.get(tipo_wa, TipoMensaje.OTRO)
    perfil = contacto.get("profile") or {}
    referido = (mensaje.get("reaction") or {}).get("message_id") or (mensaje.get("context") or {}).get("id") or ""
    return canales.EntranteNormalizado(
        id_externo=mensaje["id"], id_identidad=identidades.resolver(bandeja, user_id, wa_id),
        nombre=perfil.get("name") or perfil.get("username") or "", telefono=wa_id, tipo=tipo,
        cuerpo=_texto_de(mensaje, tipo_wa), adjuntos=adjuntos, momento=_momento(mensaje.get("timestamp")),
        id_respuesta_a=referido,
    )  # fmt: skip


def _ligar_por_clave(bandeja, clave: str, wamid: str) -> None:
    """Si el proceso que envió murió sin ver la respuesta, el acuse trae lo que se perdió. El mensaje deja la espera y el
    acuse lo saca de la cola: así no se manda dos veces."""
    try:
        clave_envio = uuid.UUID(clave)
    except (ValueError, AttributeError, TypeError):
        return
    Mensaje.objects.filter(bandeja=bandeja, clave_envio=clave_envio, direccion=Direccion.SALIENTE,
                           id_externo__isnull=True).update(id_externo=wamid, proximo_intento=None, enviando_desde=None)  # fmt: skip


def _estado(acuse: dict, bandeja) -> canales.EstadoNormalizado | None:
    estado = ESTADOS.get(acuse.get("status"))
    if estado is None or not acuse.get("id"):
        return None
    _ligar_por_clave(bandeja, acuse.get("biz_opaque_callback_data"), acuse["id"])
    error = ""
    if acuse.get("errors"):
        primero = acuse["errors"][0]
        detalle = (primero.get("error_data") or {}).get("details") or ""
        error = " ".join(filter(None, [str(primero.get("code") or ""), primero.get("title") or "", detalle]))
    return canales.EstadoNormalizado(id_externo=acuse["id"], estado=estado, error=error)


def normalizar(payload: dict, bandeja) -> list:
    """Solo lo de `messages` del número de esta bandeja; lo demás lo atiende `ruteo` o se ignora."""
    propio = str(bandeja.config.get("phone_number_id") or "")
    items = []
    for entrada in payload.get("entry") or []:
        for cambio in entrada.get("changes") or []:
            valor = cambio.get("value") or {}
            if cambio.get("field") != "messages" or str((valor.get("metadata") or {}).get("phone_number_id")) != propio:
                continue
            for error in valor.get("errors") or []:
                log.warning("WhatsApp avisó un error en la bandeja %s: %s", bandeja.pk, error.get("code"))
            contactos = valor.get("contacts") or []
            for mensaje in valor.get("messages") or []:
                if mensaje.get("type") == "system":
                    identidades.aplicar_cambio(bandeja, mensaje.get("system") or {}, mensaje.get("from") or "")
                    continue
                item = _entrante(mensaje, contactos, bandeja)
                if item is not None:
                    items.append(item)
            items.extend(filter(None, (_estado(a, bandeja) for a in valor.get("statuses") or [])))
    return items
