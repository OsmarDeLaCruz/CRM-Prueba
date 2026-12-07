"""Del webhook de `page` a lo que entiende la bandeja. La forma está citada en el docstring del paquete. Cada campo es
opcional para este código: Meta agrega y omite propiedades por versión."""

import logging
import uuid
from urllib.parse import unquote, urlsplit

from djangom.bandeja import canales
from djangom.bandeja.models import Direccion, EstadoEntrega, Mensaje, TipoMensaje

from . import hilos

log = logging.getLogger(__name__)

MEDIOS = {
    "image": TipoMensaje.IMAGEN,
    "video": TipoMensaje.VIDEO,
    "audio": TipoMensaje.AUDIO,
    "file": TipoMensaje.DOCUMENTO,
    "sticker": TipoMensaje.IMAGEN,
}


def _nombre_de_url(url: str) -> str:
    """El nombre de un archivo: el webhook solo lo trae en su enlace, y sin él `adjuntos` no sabe la extensión."""
    return unquote(urlsplit(url).path).replace("\\", "/").rsplit("/", 1)[-1]


def _contenido(mensaje: dict) -> tuple[str, str, tuple]:
    """(tipo, cuerpo, adjuntos). Lo que no es un archivo que bajar, como un enlace compartido, llega como texto."""
    lineas, adjuntos, tipo = [mensaje.get("text") or ""], [], None
    for adjunto in mensaje.get("attachments") or []:
        clase, datos = adjunto.get("type") or "", adjunto.get("payload")
        datos = datos if isinstance(datos, dict) else {}
        url = datos.get("url") or adjunto.get("url") or ""
        if clase in MEDIOS and url:
            nombre = _nombre_de_url(url) if clase == "file" else ""
            adjuntos.append(canales.AdjuntoEntrante(url=url, nombre=nombre))
            tipo = tipo or MEDIOS[clase]
        elif url:
            lineas.append(" ".join(filter(None, [datos.get("title") or adjunto.get("title"), url])))
        else:
            lineas.append(f"[Mensaje de tipo {clase or 'desconocido'}]")
    cuerpo = "\n".join(filter(None, lineas))
    return tipo or (TipoMensaje.TEXTO if cuerpo else TipoMensaje.OTRO), cuerpo, tuple(adjuntos)


def _entrante(evento: dict, psid: str, bandeja, *, en_espera: bool) -> canales.EntranteNormalizado | None:
    mensaje = evento["message"]
    mid = mensaje.get("mid") or ""
    if not mid:
        return None  # `admin_text` de un traspaso: no es un mensaje, y Meta dice que tampoco cambia de dueño el hilo
    tipo, cuerpo, adjuntos = _contenido(mensaje)
    momento = hilos.momento_de(evento.get("timestamp"))
    citado = (mensaje.get("reply_to") or {}).get("mid") or ""
    if en_espera:
        hilos.registrar_de_otra_app(bandeja, psid, mid, direccion=Direccion.ENTRANTE, tipo=tipo, cuerpo=cuerpo,
                                    adjuntos=adjuntos, momento=momento, id_respuesta_a=citado)  # fmt: skip
        return None
    return canales.EntranteNormalizado(id_externo=mid, id_identidad=psid, tipo=tipo, cuerpo=cuerpo, adjuntos=adjuntos,
                                       momento=momento, id_respuesta_a=citado)  # fmt: skip


def _ligar_por_clave(bandeja, clave, mid: str) -> None:
    """Si el proceso que envió murió sin ver la respuesta, el eco trae lo que se perdió, y ese mensaje ya no se reenvía."""
    try:
        clave_envio = uuid.UUID(str(clave))
    except ValueError:
        return
    Mensaje.objects.filter(bandeja=bandeja, clave_envio=clave_envio, direccion=Direccion.SALIENTE,
                           id_externo__isnull=True).update(id_externo=mid, proximo_intento=None, enviando_desde=None)  # fmt: skip


def _eco(evento: dict, bandeja) -> list:
    """Lo que la Página mandó. Lo nuestro es un acuse, nunca otro mensaje: si la respuesta del envío aún no llega, la bandeja lo
    guarda como acuse adelantado. Lo que mandó otra app o la bandeja de Meta se guarda como historia."""
    mensaje = evento["message"]
    mid, psid = mensaje.get("mid") or "", str((evento.get("recipient") or {}).get("id") or "")
    if not mid or not psid:
        return []
    _ligar_por_clave(bandeja, mensaje.get("metadata"), mid)
    nuestro = Mensaje.objects.filter(bandeja=bandeja, id_externo=mid).exists()
    if nuestro or str(mensaje.get("app_id") or "") == hilos.app_propia():
        return [canales.EstadoNormalizado(id_externo=mid, estado=EstadoEntrega.ENVIADO)]
    tipo, cuerpo, adjuntos = _contenido(mensaje)
    hilos.registrar_de_otra_app(bandeja, psid, mid, direccion=Direccion.SALIENTE, tipo=tipo, cuerpo=cuerpo, adjuntos=adjuntos,
                                momento=hilos.momento_de(evento.get("timestamp")))  # fmt: skip
    return []


def _por_marca(bandeja, psid: str, marca, estado: str, estados_previos: tuple) -> list:
    """`watermark`: todo lo enviado hasta ese momento. `read` solo trae esto, y `delivery.mids` puede faltar.

    shortcut: `Mensaje.momento` es la hora local del envío, y `watermark` la de Meta; con el reloj muy desfasado un acuse se
    atrasa hasta el siguiente. Mejorar si se ve en producción."""
    limite = hilos.momento_de(marca)
    if limite is None:
        return []
    filas = Mensaje.objects.filter(
        bandeja=bandeja, conversacion__identidad__id_externo=psid, direccion=Direccion.SALIENTE, id_externo__isnull=False,
        momento__lte=limite, estado__in=estados_previos,
    )  # fmt: skip
    return [canales.EstadoNormalizado(id_externo=f.id_externo, estado=estado) for f in filas]


def _acuses(evento: dict, psid: str, bandeja) -> list:
    if isinstance(evento.get("delivery"), dict):
        datos = evento["delivery"]
        items = [canales.EstadoNormalizado(id_externo=mid, estado=EstadoEntrega.ENTREGADO) for mid in datos.get("mids") or []]
        return items + _por_marca(bandeja, psid, datos.get("watermark"), EstadoEntrega.ENTREGADO, (EstadoEntrega.ENVIADO,))
    if isinstance(evento.get("read"), dict):
        previos = (EstadoEntrega.ENVIADO, EstadoEntrega.ENTREGADO)
        return _por_marca(bandeja, psid, evento["read"].get("watermark"), EstadoEntrega.LEIDO, previos)
    return []


def _postback(evento: dict, psid: str) -> canales.EntranteNormalizado:
    """Un botón como «Empezar» abre la ventana igual que un mensaje, y a veces es lo primero que hace la persona."""
    datos = evento["postback"]
    timestamp = evento.get("timestamp")
    return canales.EntranteNormalizado(
        id_externo=datos.get("mid") or f"postback:{psid}:{timestamp}", id_identidad=psid,
        cuerpo=datos.get("title") or datos.get("payload") or "[Botón]", momento=hilos.momento_de(timestamp),
    )  # fmt: skip


def _evento(evento: dict, bandeja, *, en_espera: bool) -> list:
    mensaje = evento.get("message")
    if isinstance(mensaje, dict) and mensaje.get("is_echo"):
        return _eco(evento, bandeja)
    psid = str((evento.get("sender") or {}).get("id") or "")
    if not psid:
        log.warning("Messenger: evento sin PSID en la bandeja %s", bandeja.pk)
        return []
    if any(llave in evento for llave in hilos.LLAVES_TRASPASO):
        hilos.aplicar_traspaso(bandeja, psid, evento)
        return []
    es_mensaje, es_boton = isinstance(mensaje, dict), isinstance(evento.get("postback"), dict)
    if not (es_mensaje or es_boton):
        return _acuses(evento, psid, bandeja)
    momento = hilos.momento_de(evento.get("timestamp"))
    if en_espera and es_boton:
        # En `standby` el botón llega sin su contenido: basta para saber que el hilo no es nuestro.
        conversacion = hilos.conversacion_de(bandeja, psid)
        if conversacion is not None:
            hilos.marcar(conversacion, es_ajeno=True, momento=momento)
        return []
    item = _entrante(evento, psid, bandeja, en_espera=en_espera) if es_mensaje else _postback(evento, psid)
    conversacion = hilos.conversacion_de(bandeja, psid)
    if conversacion is not None and (item is not None or en_espera):
        hilos.marcar(conversacion, es_ajeno=en_espera, momento=momento)
    return [item] if item is not None else []


def normalizar(payload: dict, bandeja) -> list:
    propia = str(bandeja.config.get("page_id") or "")
    items = []
    for entrada in payload.get("entry") or []:
        if str(entrada.get("id")) != propia:
            continue
        for evento in entrada.get("messaging") or []:
            items.extend(_evento(evento, bandeja, en_espera=False))
        for evento in entrada.get("standby") or []:
            items.extend(_evento(evento, bandeja, en_espera=True))
    return items
