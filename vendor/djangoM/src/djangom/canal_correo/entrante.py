"""De un webhook `email.received` a lo que entiende la bandeja. Corre en la transacción de `entrada.procesar`: si algo
falla, nada queda y el evento se reintenta."""

import hashlib
from datetime import datetime

from anymail.exceptions import AnymailInvalidAddress
from django.core.exceptions import ImproperlyConfigured

from djangom.bandeja import canales, salida
from djangom.conf import ajuste

from . import hilos, resend, saneo
from .cabeceras import (
    DMARC_FALLIDO,
    TOPE_DIRECCION_SIN_AUTENTICAR,
    con_remitente_revisado,
    direcciones_de,
    identidad_sin_autenticar,
    ids_de,
    limpiar,
    limpiar_asunto,
    llave_asunto,
    motivo_de_autorrespuesta,
    motivo_sin_autenticar,
    normalizar_direccion,
    recortar_referencias,
)
from .models import CorreoDeMensaje, CorreoIgnorado, MotivoIgnorado


def direccion_de(bandeja) -> str:
    """Sin dirección propia no se sabe qué correo es de esta bandeja: mejor un error a la vista que aceptarlos todos."""
    direccion = normalizar_direccion((bandeja.config or {}).get("direccion"))
    if not direccion:
        raise ImproperlyConfigured(f"La bandeja {bandeja.pk} necesita una dirección válida en config['direccion'].")
    return direccion


def _momento(valor) -> datetime | None:
    """La hora del proveedor: el `Date` del correo lo escribe el remitente."""
    try:
        return datetime.fromisoformat(str(valor).replace("Z", "+00:00"))
    except ValueError:
        return None


def _id_externo(remitente: str, message_id: str, email_id: str) -> str:
    """Incluye a la identidad: si no, cualquiera bloquearía un correo ajeno mandando antes uno con el mismo Message-ID, también
    quien falsifica el `From` de su dueño."""
    if not message_id:
        return f"resend:{email_id}"
    return "correo:" + hashlib.sha256(f"{remitente}\0{message_id}".encode()).hexdigest()


def _ignorar(bandeja, email_id: str, de, asunto: str, motivo: str, detalle: str = "") -> list:
    CorreoIgnorado.objects.get_or_create(
        bandeja=bandeja, id_proveedor=email_id[:255],
        defaults={"remitente": limpiar(de)[:320], "asunto": asunto, "motivo": motivo, "detalle": detalle[:255]},
    )  # fmt: skip
    return []


def _remitente(mensaje) -> tuple[str, str]:
    """(dirección normalizada, nombre visible). Con varios `From` no se elige: no se sabe de quién es. Un `From` roto lo
    manda cualquiera: tiene que acabar en «ignorado», no en un evento que se reintenta."""
    try:
        de = mensaje.from_email
    except AnymailInvalidAddress:
        return "", ""
    if de is None or isinstance(de, list):
        return "", ""
    return normalizar_direccion(de.addr_spec), limpiar(de.display_name)


def _parte(mensaje, tipo: str) -> str:
    """El cuerpo de ese tipo. Con un `charset` inventado, `AnymailInboundMessage` lanza `LookupError`: se lee como UTF-8."""
    try:
        return (mensaje.text if tipo == "text/plain" else mensaje.html) or ""
    except (LookupError, UnicodeError):
        for parte in mensaje.walk():
            if parte.get_content_type() == tipo and not parte.is_attachment():
                return (parte.get_payload(decode=True) or b"").decode("utf-8", "replace")
    return ""


def _adjuntos(email_id: str, filas) -> tuple[tuple, dict]:
    adjuntos, cids = [], {}
    for fila in filas or []:
        adjunto_id = str(fila.get("id") or "")
        if not adjunto_id:
            continue
        adjuntos.append(canales.AdjuntoEntrante(
            id_externo=f"{email_id}/{adjunto_id}", nombre=limpiar(fila.get("filename")),
            mime=limpiar(fila.get("content_type")),
        ))  # fmt: skip
        if fila.get("content_id"):
            cids[limpiar(fila["content_id"]).strip("<>")] = f"{email_id}/{adjunto_id}"
    return tuple(adjuntos), cids


def normalizar(data: dict, bandeja, credenciales: dict) -> list:
    email_id = str(data.get("email_id") or "")
    if not email_id:
        return []
    propia = direccion_de(bandeja)
    destinos = (data.get(c) or [] for c in ("to", "cc", "bcc", "received_for"))
    if propia not in direcciones_de([d for grupo in destinos for d in grupo]):
        return []  # Los webhooks de Resend son por cuenta: es de otra bandeja, y esa lo procesa.

    leido = resend.leer(email_id, credenciales)
    correo, datos = leido.mensaje, leido.datos
    asunto = limpiar_asunto(correo.subject or datos.get("subject") or data.get("subject"))
    remitente, nombre = _remitente(correo)
    de = correo["From"] or data.get("from")
    if not remitente:
        return _ignorar(bandeja, email_id, de, asunto, MotivoIgnorado.REMITENTE_INVALIDO)
    if remitente == propia:
        return _ignorar(bandeja, email_id, remitente, asunto, MotivoIgnorado.DIRECCION_PROPIA)
    if motivo := motivo_de_autorrespuesta(correo):
        return _ignorar(bandeja, email_id, remitente, asunto, MotivoIgnorado.AUTORRESPUESTA, motivo)
    autenticacion = con_remitente_revisado(datos.get("authentication") or None, remitente, datos.get("from"))
    motivo = motivo_sin_autenticar(autenticacion)
    if motivo == DMARC_FALLIDO and ajuste("CORREO_RECHAZAR_DMARC", False):
        return _ignorar(bandeja, email_id, remitente, asunto, MotivoIgnorado.DMARC)
    if motivo and len(remitente) > TOPE_DIRECCION_SIN_AUTENTICAR:
        return _ignorar(bandeja, email_id, remitente, asunto, MotivoIgnorado.REMITENTE_INVALIDO, "Sin autenticar y demasiado larga.")
    # Su propia identidad: así no hereda contacto ni entra a una conversación del dueño de la dirección, ni citando su hilo.
    identidad = identidad_sin_autenticar(remitente) if motivo else remitente

    message_id = next(iter(ids_de(correo["Message-ID"] or datos.get("message_id") or data.get("message_id"))), "")
    en_respuesta_a, referencias = ids_de(correo["In-Reply-To"]), ids_de(correo["References"])
    citados = list(dict.fromkeys([*en_respuesta_a, *reversed(referencias)]))
    id_externo = _id_externo(identidad, message_id, email_id)
    hilo = hilos.resolver(bandeja, identidad, citados=citados, asunto=asunto)

    texto, html_crudo = _parte(correo, "text/plain").strip(), _parte(correo, "text/html")
    html, bloqueadas = saneo.html_seguro(html_crudo)
    # El cuerpo también viaja en el evento y al bot: un correo de 40 MB no debe llegar entero.
    tope = int(ajuste("CORREO_TEXTO_MAX_KB", 512)) * 1024
    cuerpo = (texto or saneo.texto_de_html(html_crudo[:tope]) or asunto)[:tope]
    adjuntos, cids = _adjuntos(email_id, datos.get("attachments") or data.get("attachments"))
    CorreoDeMensaje.objects.get_or_create(
        bandeja=bandeja, id_externo=id_externo[:255],
        defaults={
            "message_id": message_id, "asunto": asunto, "asunto_llave": llave_asunto(asunto),
            "referencias": " ".join(recortar_referencias(list(dict.fromkeys([*referencias, *en_respuesta_a])))),
            "html": html, "imagenes_bloqueadas": bloqueadas, "cids": cids, "autenticacion": autenticacion,
        },
    )  # fmt: skip
    tipo = "texto"
    if not (texto or html_crudo) and adjuntos:
        tipo = salida.tipo_de_mime(adjuntos[0].mime)
    return [canales.EntranteNormalizado(
        id_externo=id_externo, id_identidad=identidad, nombre=nombre, correo=remitente, tipo=tipo, cuerpo=cuerpo,
        adjuntos=adjuntos, momento=_momento(data.get("created_at")), id_respuesta_a=next(iter(en_respuesta_a), ""),
        hilo=id_externo if hilo is None else hilo,
    )]  # fmt: skip
