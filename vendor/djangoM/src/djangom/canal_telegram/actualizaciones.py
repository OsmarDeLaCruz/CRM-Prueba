"""De un `Message` de Telegram a lo que entiende la bandeja. Sin efectos: lo demás lo decide `canal`.

Los ids van como `<chat>:<mensaje>`: `message_id` solo es único dentro de su chat, y la bandeja exige uno por bandeja."""

from datetime import UTC, datetime

from djangom.bandeja.canales import AdjuntoEntrante, EntranteNormalizado
from djangom.bandeja.models import TipoMensaje

PREFIJO_EDICION = "[Editado]"
NO_ADMITIDO = "[Mensaje de Telegram no admitido]"


def id_de(chat, mensaje) -> str:
    return f"{chat}:{mensaje}"


def fecha(epoca) -> datetime | None:
    return datetime.fromtimestamp(epoca, UTC) if epoca else None


def _sticker(s: dict, mid):
    if s.get("is_video"):
        return TipoMensaje.VIDEO, s, f"sticker-{mid}.webm", "video/webm"
    if s.get("is_animated"):
        return TipoMensaje.OTRO, s, f"sticker-{mid}.tgs", "application/x-tgsticker"
    return TipoMensaje.IMAGEN, s, f"sticker-{mid}.webp", "image/webp"


def _medio(m: dict):
    """(tipo, objeto con `file_id`, nombre, mime) del archivo del mensaje, o None. `animation` va antes de `document`
    porque la API manda los dos en una animación. Los nombres inventados llevan extensión para que `adjuntos` los revise."""
    mid = m.get("message_id")
    if m.get("photo"):
        foto = max(m["photo"], key=lambda p: p.get("width", 0) * p.get("height", 0))
        return TipoMensaje.IMAGEN, foto, f"foto-{mid}.jpg", "image/jpeg"
    if "sticker" in m:
        return _sticker(m["sticker"], mid)
    for campo, tipo, nombre, mime in (
        ("animation", TipoMensaje.VIDEO, f"animacion-{mid}.mp4", "video/mp4"),
        ("video", TipoMensaje.VIDEO, f"video-{mid}.mp4", "video/mp4"),
        ("video_note", TipoMensaje.VIDEO, f"video-{mid}.mp4", "video/mp4"),
        ("voice", TipoMensaje.AUDIO, f"voz-{mid}.ogg", "audio/ogg"),
        ("audio", TipoMensaje.AUDIO, f"audio-{mid}.mp3", "audio/mpeg"),
        ("document", TipoMensaje.DOCUMENTO, "", ""),
    ):
        if campo in m:
            objeto = m[campo]
            return tipo, objeto, objeto.get("file_name") or nombre, objeto.get("mime_type") or mime
    return None


def _sin_archivo(m: dict) -> str:
    """El texto de lo que no es texto ni archivo: una persona tiene que enterarse de que algo llegó."""
    if "contact" in m:
        c = m["contact"]
        nombre = " ".join(filter(None, (c.get("first_name"), c.get("last_name"))))
        return f"[Contacto] {nombre} {c.get('phone_number', '')}".strip()
    if "venue" in m:
        return f"[Lugar] {m['venue'].get('title', '')}, {m['venue'].get('address', '')}"
    if "location" in m:
        return f"[Ubicación] {m['location'].get('latitude')}, {m['location'].get('longitude')}"
    if "poll" in m:
        return f"[Encuesta] {m['poll'].get('question', '')}"
    if "dice" in m:
        return f"[Dado] {m['dice'].get('emoji', '')} {m['dice'].get('value', '')}"
    return NO_ADMITIDO


def _nombre(m: dict) -> str:
    de = m.get("from") or m.get("chat") or {}
    return " ".join(filter(None, (de.get("first_name"), de.get("last_name")))) or de.get("username", "")


def _telefono(m: dict) -> str:
    """Telegram no da el teléfono de nadie. Solo cuenta el contacto propio (`user_id` igual a quien lo manda): cualquiera
    puede compartir el número de otro, y con eso se ataría a un contacto ajeno."""
    contacto, de = m.get("contact") or {}, m.get("from") or {}
    if contacto.get("user_id") and contacto["user_id"] == de.get("id"):
        return contacto.get("phone_number", "")
    return ""


def entrante(mensaje: dict, *, update_id=None, editado: bool = False) -> EntranteNormalizado:
    """Una edición es otro mensaje: su id lleva `edit_date`, porque un mismo mensaje se edita varias veces. Los efímeros
    traen `message_id` 0 y su otro id se puede reusar: solo el update los distingue."""
    chat = mensaje["chat"]["id"]
    medio = _medio(mensaje)
    cuerpo = mensaje.get("text") or mensaje.get("caption") or ""
    adjuntos, tipo = (), TipoMensaje.TEXTO
    if medio is not None:
        tipo, objeto, nombre, mime = medio
        adjuntos = (AdjuntoEntrante(id_externo=objeto["file_id"], nombre=nombre, mime=mime),)
    elif not cuerpo:
        cuerpo, tipo = _sin_archivo(mensaje), TipoMensaje.OTRO
    original = id_de(chat, mensaje.get("message_id") or f"u{update_id}")
    if editado:
        id_externo = f"{original}:e{mensaje.get('edit_date') or update_id}"
        id_respuesta_a, momento = original, fecha(mensaje.get("edit_date")) or fecha(mensaje.get("date"))
        cuerpo = f"{PREFIJO_EDICION} {cuerpo}".strip()
    else:
        id_externo, momento = original, fecha(mensaje.get("date"))
        citado = mensaje.get("reply_to_message") or {}
        id_respuesta_a = id_de(chat, citado["message_id"]) if citado.get("message_id") else ""
    return EntranteNormalizado(
        id_externo=id_externo, id_identidad=str(chat), nombre=_nombre(mensaje), telefono=_telefono(mensaje), tipo=tipo,
        cuerpo=cuerpo, adjuntos=adjuntos, momento=momento, id_respuesta_a=id_respuesta_a,
    )  # fmt: skip
