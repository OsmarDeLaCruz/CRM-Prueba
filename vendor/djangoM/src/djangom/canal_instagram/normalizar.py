"""Del webhook a lo que entiende la bandeja. La forma está citada en el docstring del paquete. Cada campo es opcional para este
código: Meta dice que la estructura varía por login y por evento.

Corre en la transacción del evento de bandeja, así que lo que no es «entrante» ni «estado» (ecos, ediciones, borrados) se
aplica aquí mismo, y repetirlo no cambia nada."""

import logging
from datetime import UTC, datetime
from functools import partial

from django.db import transaction
from django.utils import timezone

from djangom.bandeja import canales, salida
from djangom.bandeja.models import (
    AdjuntoDeMensaje,
    Cambio,
    Conversacion,
    Direccion,
    EstadoEntrega,
    IdentidadDeCanal,
    Mensaje,
    TipoMensaje,
    base,
)

from . import perfiles
from .models import ComentarioInstagram, hilo_de
from .ruteo import CAMPOS_COMENTARIO

log = logging.getLogger(__name__)

MEDIOS = {"image": TipoMensaje.IMAGEN, "video": TipoMensaje.VIDEO, "audio": TipoMensaje.AUDIO, "file": TipoMensaje.DOCUMENTO}
HISTORIAS = {"story_mention": "[Te mencionó en una historia]", "story": "[Historia compartida]",
             "ig_story": "[Historia compartida]"}  # fmt: skip
COMPARTIDOS = ("share", "ig_post", "ig_reel", "reel")
BORRADO = "[La persona borró este mensaje]"
# Un timestamp en segundos no llega a esto hasta el año 5138.
ES_MILISEGUNDOS = 100_000_000_000


def _momento(valor) -> datetime | None:
    try:
        numero = int(valor)
        return datetime.fromtimestamp(numero / 1000 if numero > ES_MILISEGUNDOS else numero, tz=UTC)
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _id(bloque) -> str:
    return str((bloque or {}).get("id") or "")


def _contenido(mensaje: dict) -> tuple[str, tuple, str]:
    """(tipo, adjuntos, cuerpo). Sin la mime: la dice el CDN al bajar. Un compartido no se baja: es de otra cuenta, y queda
    su enlace. Durante la transición, Meta manda el mismo con `share` y con `ig_post`."""
    tipo, adjuntos, textos = TipoMensaje.TEXTO, [], [mensaje.get("text") or ""]
    for adjunto in mensaje.get("attachments") or []:
        clase, datos = adjunto.get("type"), adjunto.get("payload") or {}
        url = datos.get("url") or ""
        if clase in COMPARTIDOS:
            tipo = TipoMensaje.OTRO
            linea = " ".join(filter(None, ["[Publicación compartida]", datos.get("title"), url]))
            if linea not in textos:
                textos.append(linea)
            continue
        tipo = MEDIOS.get(clase, TipoMensaje.OTRO)
        if clase in HISTORIAS:
            textos.append(HISTORIAS[clase])
        if url:
            adjuntos.append(canales.AdjuntoEntrante(url=url))
    historia = (mensaje.get("reply_to") or {}).get("story") or {}
    if historia.get("url"):
        adjuntos.append(canales.AdjuntoEntrante(url=historia["url"]))
    if mensaje.get("is_unsupported"):
        tipo = TipoMensaje.OTRO
        textos.append("[Mensaje de un tipo que Instagram no deja leer]")
    return tipo, tuple(adjuntos), "\n".join(filter(None, textos))


def _programar_nombre(bandeja, igsid: str) -> None:
    """La persona escribió: ya se le puede pedir el perfil."""
    if not IdentidadDeCanal.objects.filter(bandeja=bandeja, id_externo=igsid).exclude(nombre_visible="").exists():
        transaction.on_commit(partial(perfiles.completar_nombre, bandeja.pk, igsid), robust=True, using=base())


def _entrante(evento: dict, mensaje: dict, bandeja, igsid: str) -> canales.EntranteNormalizado:
    tipo, adjuntos, cuerpo = _contenido(mensaje)
    respuesta = mensaje.get("reply_to") or {}
    _programar_nombre(bandeja, igsid)
    return canales.EntranteNormalizado(
        id_externo=mensaje["mid"], id_identidad=igsid, tipo=tipo, cuerpo=cuerpo, adjuntos=adjuntos,
        momento=_momento(evento.get("timestamp")),
        id_respuesta_a=respuesta.get("mid") or (respuesta.get("story") or {}).get("id") or "",
    )  # fmt: skip


def _en_vuelo(bandeja, igsid: str, tipo: str, cuerpo: str) -> Mensaje | None:
    """El saliente que este eco confirma. La API no devuelve ninguna llave nuestra, así que se empata por persona y contenido,
    y solo con lo ya intentado: lo que sigue en cola sin intento no pudo haber salido. Cruza hilos porque el eco de una
    respuesta privada llega como DM.

    Si el contenido no cuadra pero hay un POST a medias a esa persona, el eco se le atribuye: Meta puede alterar lo que
    devuelve (la respuesta privada lleva un enlace a la publicación), y tomarlo por ajeno haría chocar el id cuando vuelva
    el POST, y un mensaje que sí salió quedaría fallido e invitando a reenviarlo.

    shortcut: lo escrito desde el teléfono justo durante ese POST se pierde del hilo, y dos mensajes iguales en vuelo pueden
    cruzar sus ids. Mejorar si Meta llega a devolver una llave nuestra en el eco."""
    intentados = Mensaje.objects.filter(
        bandeja=bandeja, conversacion__identidad__id_externo=igsid, direccion=Direccion.SALIENTE,
        estado=EstadoEntrega.EN_COLA, id_externo__isnull=True, intentos__gte=1,
    ).order_by("pk")  # fmt: skip
    return intentados.filter(tipo=tipo, cuerpo=cuerpo).first() or intentados.filter(enviando_desde__isnull=False).first()


def _saliente_ajeno(bandeja, igsid: str, mid: str, tipo: str, adjuntos: tuple, cuerpo: str, momento) -> None:
    """Lo que el negocio escribió desde la app de Instagram o desde otra integración. Se conserva para que el hilo cuente la
    historia completa; no abre la ventana ni suma sin leer. Marcado contaminado porque ninguna persona de este CRM lo vio
    antes de salir."""
    identidad, _ = IdentidadDeCanal.objects.get_or_create(bandeja=bandeja, id_externo=igsid)
    conversacion, _ = Conversacion.objects.get_or_create(identidad=identidad, hilo_externo="", defaults={"bandeja": bandeja})
    ahora = timezone.now()
    nuevo = Mensaje.objects.create(
        bandeja=bandeja, conversacion=conversacion, direccion=Direccion.SALIENTE, tipo=tipo, cuerpo=cuerpo.replace("\x00", ""),
        id_externo=mid, estado=EstadoEntrega.ENVIADO, contaminado=True, momento=momento or ahora,
    )  # fmt: skip
    for adjunto in adjuntos:
        AdjuntoDeMensaje.objects.create(mensaje=nuevo, url_externa=adjunto.url)
    Conversacion.objects.filter(pk=conversacion.pk).update(ultima_actividad_en=ahora)
    salida.refrescar_saliente(conversacion.pk)
    Cambio.anotar(conversacion, "mensaje")
    if adjuntos:
        transaction.on_commit(partial(salida.programar_adjuntos, nuevo.pk), robust=True, using=base())


def _eco(evento: dict, mensaje: dict, bandeja) -> list:
    """Sin duplicar. Ya conocido, nada. Con un envío a medias, lo confirma: es lo que evita reenviar tras un 5xx ambiguo, y lo
    que hace inofensivo que el eco le gane a la respuesta del POST. Si no, es de otro lado."""
    mid, igsid = mensaje["mid"], _id(evento.get("recipient"))
    if not igsid or Mensaje.objects.filter(bandeja=bandeja, id_externo=mid).exists():
        return []
    tipo, adjuntos, cuerpo = _contenido(mensaje)
    pendiente = _en_vuelo(bandeja, igsid, tipo, cuerpo)
    if pendiente is not None:
        Mensaje.objects.filter(pk=pendiente.pk).update(id_externo=mid, proximo_intento=None, enviando_desde=None)
        return [canales.EstadoNormalizado(id_externo=mid, estado=EstadoEntrega.ENVIADO)]
    _saliente_ajeno(bandeja, igsid, mid, tipo, adjuntos, cuerpo, _momento(evento.get("timestamp")))
    return []


def _editado(edicion: dict, bandeja) -> None:
    """Meta también avisa con `num_edit` 0 de mensajes que no se han editado: eso no es una edición."""
    try:
        veces = int(edicion.get("num_edit") or 0)
    except (TypeError, ValueError):
        veces = 0
    if veces < 1 or not edicion.get("mid") or not edicion.get("text"):
        return
    fila = Mensaje.objects.filter(bandeja=bandeja, id_externo=edicion["mid"]).select_related("conversacion").first()
    if fila is None:
        return
    fila.cuerpo = str(edicion["text"]).replace("\x00", "")
    fila.save(update_fields=["cuerpo"])
    Cambio.anotar(fila.conversacion, "mensaje")


def _borrado(mid: str, bandeja) -> None:
    """Lo que la persona borró deja de leerse aquí. Los adjuntos se quedan: borrar archivos es decisión del CRM."""
    fila = Mensaje.objects.filter(bandeja=bandeja, id_externo=mid, direccion=Direccion.ENTRANTE)
    fila = fila.select_related("conversacion").first()
    if fila is None or fila.cuerpo == BORRADO:
        return
    fila.cuerpo = BORRADO
    fila.save(update_fields=["cuerpo"])
    Cambio.anotar(fila.conversacion, "mensaje")


def _reaccion(evento: dict, reaccion: dict, igsid: str) -> canales.EntranteNormalizado | None:
    """La reacción no trae id propio: cada una es un evento de esa persona sobre ese mensaje, en ese momento."""
    mid = reaccion.get("mid")
    if not mid:
        return None
    cuerpo = reaccion.get("emoji") or reaccion.get("reaction") or ""
    if reaccion.get("action") == "unreact":
        cuerpo = "[Quitó su reacción]"
    return canales.EntranteNormalizado(
        id_externo=f"reaccion:{mid}:{igsid}:{evento.get('timestamp')}", id_identidad=igsid, tipo=TipoMensaje.OTRO,
        cuerpo=cuerpo, momento=_momento(evento.get("timestamp")), id_respuesta_a=mid,
    )  # fmt: skip


def _de_mensajeria(evento: dict, bandeja, propio: str) -> list:
    emisor, destino = _id(evento.get("sender")), _id(evento.get("recipient"))
    mensaje = evento.get("message")
    if isinstance(mensaje, dict):
        if mensaje.get("is_self") or emisor == destino:
            return []
        if not mensaje.get("mid"):
            # Un aviso de traspaso de Business Agent no tiene mensaje detrás.
            log.info("Instagram: aviso sin mid en la bandeja %s", bandeja.pk)
            return []
        if mensaje.get("is_deleted"):
            _borrado(mensaje["mid"], bandeja)
            return []
        if mensaje.get("is_echo") or emisor == propio:
            return _eco(evento, mensaje, bandeja)
        return [_entrante(evento, mensaje, bandeja, emisor)] if emisor else []
    if isinstance(evento.get("message_edit"), dict):
        _editado(evento["message_edit"], bandeja)
        return []
    if emisor == propio or not emisor:
        return []
    if isinstance(evento.get("reaction"), dict):
        return list(filter(None, [_reaccion(evento, evento["reaction"], emisor)]))
    if isinstance(evento.get("read"), dict):
        mid = evento["read"].get("mid")
        return [canales.EstadoNormalizado(id_externo=mid, estado=EstadoEntrega.LEIDO)] if mid else []
    if isinstance(evento.get("postback"), dict):
        boton = evento["postback"]
        marca = boton.get("mid") or f"postback:{emisor}:{evento.get('timestamp')}"
        _programar_nombre(bandeja, emisor)
        return [canales.EntranteNormalizado(id_externo=marca, id_identidad=emisor, cuerpo=boton.get("title") or "",
                                            momento=_momento(evento.get("timestamp")))]  # fmt: skip
    return []


def _comentario(cambio: dict, tiempo, bandeja, propio: str) -> canales.EntranteNormalizado | None:
    """Su propia conversación, con el username como nombre. Los comentarios de la cuenta misma son eco, no conversación."""
    valor = cambio.get("value") or {}
    autor, id_comentario = valor.get("from") or {}, str(valor.get("id") or valor.get("comment_id") or "")
    igsid = _id(autor)
    if not id_comentario or not igsid:
        log.warning("Instagram: comentario sin id o sin autor en la bandeja %s", bandeja.pk)
        return None
    if igsid == propio:
        return None
    texto, media = valor.get("text") or "", valor.get("media") or {}
    momento = _momento(tiempo) or timezone.now()
    usuario = str(bandeja.config.get("username") or "").lower()
    ComentarioInstagram.objects.get_or_create(bandeja=bandeja, id_externo=id_comentario[:64], defaults={
        "autor": igsid[:255], "media_id": str(media.get("id") or "")[:64], "producto": str(media.get("media_product_type") or "")[:30],
        "padre_id": str(valor.get("parent_id") or "")[:64], "en_vivo": cambio.get("field") == "live_comments",
        "mencion": bool(usuario) and f"@{usuario}" in texto.lower(), "comentado_en": momento,
    })  # fmt: skip
    hilo = hilo_de(id_comentario[:64])
    return canales.EntranteNormalizado(id_externo=hilo, id_identidad=igsid, nombre=str(autor.get("username") or ""),
                                       cuerpo=texto or "[Comentario sin texto]", momento=momento, hilo=hilo)  # fmt: skip


def normalizar(payload: dict, bandeja) -> list:
    """Solo lo de la cuenta de esta bandeja."""
    propio, items = str(bandeja.config.get("ig_id") or ""), []
    for entrada in payload.get("entry") or []:
        if str(entrada.get("id") or "") != propio:
            continue
        for evento in entrada.get("messaging") or []:
            items.extend(_de_mensajeria(evento, bandeja, propio))
        for cambio in entrada.get("changes") or []:
            if cambio.get("field") in CAMPOS_COMENTARIO:
                item = _comentario(cambio, entrada.get("time"), bandeja, propio)
                if item is not None:
                    items.append(item)
    return items
