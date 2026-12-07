"""Lo que sale y lo que el proveedor cuenta de ello. Corre fuera de transacción, como manda `bandeja.salida.enviar`."""

import mimetypes
from datetime import timedelta

from anymail.exceptions import (
    AnymailInvalidAddress,
    AnymailRecipientsRefused,
    AnymailRequestsAPIError,
    AnymailUnsupportedFeature,
)
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ImproperlyConfigured
from django.core.mail import EmailMessage
from django.utils import timezone

from djangom.acciones.models import Evento
from djangom.adjuntos import servicios as adjuntos
from djangom.bandeja import canales
from djangom.bandeja.models import EstadoEntrega, Mensaje
from djangom.conf import ajuste

from . import resend
from .cabeceras import (
    asunto_de_respuesta,
    direccion_de_identidad,
    direcciones_de,
    ids_de,
    limpiar,
    limpiar_asunto,
    llave_asunto,
    normalizar_direccion,
    recortar_referencias,
    remitente_visible,
)
from .entrante import direccion_de
from .models import AsuntoDeConversacion, CorreoDeMensaje, Incidencia, MotivoSupresion, Supresion

EVENTO_SUPRIMIDA = "canal_correo.direccion_suprimida"
TOPE_MENSAJES_DEL_HILO = 200
ESTADOS = {
    "email.sent": EstadoEntrega.ENVIADO,
    "email.delivered": EstadoEntrega.ENTREGADO,
    # Una queja prueba que llegó. El núcleo no deja que `fallido` le gane a `entregado`, y aquí tampoco sería cierto.
    "email.complained": EstadoEntrega.ENTREGADO,
    "email.bounced": EstadoEntrega.FALLIDO,
    "email.failed": EstadoEntrega.FALLIDO,
    "email.suppressed": EstadoEntrega.FALLIDO,
}
_RANGO_INCIDENCIA = {Incidencia.NINGUNA: 0, Incidencia.REBOTE: 1, Incidencia.QUEJA: 2}


def _filas_del_hilo(mensaje: Mensaje) -> list[CorreoDeMensaje]:
    """Lo que ya se conoce de la conversación, del más reciente al más viejo."""
    externos = list(
        Mensaje.objects.filter(conversacion_id=mensaje.conversacion_id, id_externo__isnull=False)
        .exclude(pk=mensaje.pk).order_by("-momento", "-pk").values_list("id_externo", flat=True)[:TOPE_MENSAJES_DEL_HILO]
    )  # fmt: skip
    por_externo = {f.id_externo: f for f in CorreoDeMensaje.objects.filter(bandeja_id=mensaje.bandeja_id,
                                                                           id_externo__in=externos)}  # fmt: skip
    return [por_externo[e] for e in externos if e in por_externo]


def _armar_hilo(mensaje: Mensaje, filas: list[CorreoDeMensaje]) -> tuple[str, list[str]]:
    """(In-Reply-To, References). `id_respuesta_a` solo cuenta si es de esta conversación."""
    citada = next((f for f in filas if f.id_externo == mensaje.id_respuesta_a and f.id_en_el_correo), None)
    citada = citada or next((f for f in filas if f.id_en_el_correo), None)
    if citada is None:
        return "", []
    ids = ids_de(citada.id_en_el_correo)
    if not ids:
        return "", []
    return ids[0], recortar_referencias(list(dict.fromkeys([*ids_de(citada.referencias), ids[0]])))


def _asunto(mensaje: Mensaje, filas: list[CorreoDeMensaje]) -> str:
    previa = next((f.asunto for f in filas if f.asunto), "")
    if previa:
        return asunto_de_respuesta(previa)
    inicial = AsuntoDeConversacion.objects.filter(conversacion_id=mensaje.conversacion_id).first()
    if inicial is not None:
        return limpiar_asunto(inicial.asunto)
    return limpiar_asunto((mensaje.bandeja.config or {}).get("asunto") or mensaje.bandeja.nombre)


def _archivos(mensaje: Mensaje) -> list[tuple]:
    archivos = []
    for adjunto in adjuntos.adjuntos_de(mensaje):
        with adjunto.archivo.open("rb") as abierto:
            contenido = abierto.read()
        # Por el nombre y no por el contenido: Resend descarta en silencio lo que no coincide con la extensión.
        archivos.append((adjunto.nombre, contenido, mimetypes.guess_type(adjunto.nombre)[0] or adjunto.mime))
    return archivos


def _rebasa_tope_del_bot(mensaje: Mensaje) -> bool:
    desde = timezone.now() - timedelta(hours=1)
    enviados = Mensaje.objects.filter(conversacion_id=mensaje.conversacion_id, por_bot=True, creado__gte=desde)
    return enviados.count() > int(ajuste("CORREO_BOT_TOPE_HORA", 10))


def _resultado_de_error(error: AnymailRequestsAPIError) -> canales.ResultadoEnvio:
    estado = error.status_code
    if estado == 429:
        espera = (error.response.headers.get("retry-after") or "") if error.response is not None else ""
        return canales.ResultadoEnvio.reintentar(str(error), espera_segundos=int(espera) if espera.isdigit() else 0)
    if estado is None or estado >= 500:
        return canales.ResultadoEnvio.reintentar(str(error))
    return canales.ResultadoEnvio.definitivo(str(error))


def enviar(mensaje: Mensaje, credenciales: dict) -> canales.ResultadoEnvio:
    try:
        propia = direccion_de(mensaje.bandeja)
    except ImproperlyConfigured as error:
        return canales.ResultadoEnvio.definitivo(str(error))
    destino = normalizar_direccion(direccion_de_identidad(mensaje.conversacion.identidad.id_externo))
    if not destino:
        return canales.ResultadoEnvio.definitivo("La dirección de destino no es válida.")
    if Supresion.objects.filter(bandeja_id=mensaje.bandeja_id, direccion=destino).exists():
        return canales.ResultadoEnvio.definitivo(f"{destino} está suprimida: rebotó o se quejó.")
    if mensaje.por_bot and _rebasa_tope_del_bot(mensaje):
        return canales.ResultadoEnvio.definitivo("El bot pasó su tope por hora en esta conversación: posible bucle.")

    filas = _filas_del_hilo(mensaje)
    en_respuesta_a, referencias = _armar_hilo(mensaje, filas)
    message_id = f"<{mensaje.clave_envio}@{propia.partition('@')[2]}>"
    asunto = _asunto(mensaje, filas)
    cabeceras = {"Message-ID": message_id}
    if en_respuesta_a:
        cabeceras |= {"In-Reply-To": en_respuesta_a, "References": " ".join(referencias)}
    if mensaje.por_bot:
        cabeceras |= {"Auto-Submitted": "auto-replied", "X-Auto-Response-Suppress": "All"}

    nombre = (mensaje.bandeja.config or {}).get("nombre_remitente") or mensaje.bandeja.nombre
    correo = EmailMessage(
        subject=asunto, body=mensaje.cuerpo, from_email=remitente_visible(nombre, propia), to=[destino],
        headers=cabeceras, attachments=_archivos(mensaje), connection=resend.conexion(credenciales),
    )  # fmt: skip
    correo.clave_idempotencia = str(mensaje.clave_envio)
    try:
        correo.send(fail_silently=False)
    except AnymailRequestsAPIError as error:
        return _resultado_de_error(error)
    except (AnymailInvalidAddress, AnymailRecipientsRefused, AnymailUnsupportedFeature) as error:
        return canales.ResultadoEnvio.definitivo(str(error))

    email_id = correo.anymail_status.message_id
    # Sin tocar `message_id_proveedor` ni la incidencia: su acuse pudo llegar primero.
    CorreoDeMensaje.objects.update_or_create(
        bandeja_id=mensaje.bandeja_id, id_externo=email_id,
        defaults={"message_id": message_id, "asunto": asunto, "asunto_llave": llave_asunto(asunto),
                  "referencias": " ".join(referencias)},
    )  # fmt: skip
    return canales.ResultadoEnvio.enviado(email_id)


def suprimir(bandeja, direccion: str, motivo: str, detalle: str = "") -> Supresion | None:
    """La supresión nueva con su evento, o None si la dirección no sirve o ya estaba."""
    direccion = normalizar_direccion(direccion)
    if not direccion:
        return None
    fila, creada = Supresion.objects.get_or_create(
        bandeja=bandeja, direccion=direccion, defaults={"motivo": motivo, "detalle": detalle[:2000]}
    )
    if not creada:
        return None
    Evento.objects.create(
        nombre=EVENTO_SUPRIMIDA, content_type=ContentType.objects.get_for_model(Supresion), object_id=str(fila.pk),
        datos={"accion": None, "salida": {"bandeja": bandeja.pk, "direccion": direccion, "motivo": motivo}},
    )  # fmt: skip
    return fila


def _anotar_incidencia(fila: CorreoDeMensaje, incidencia: str, detalle: str) -> None:
    if _RANGO_INCIDENCIA[incidencia] > _RANGO_INCIDENCIA[Incidencia(fila.incidencia)]:
        fila.incidencia, fila.incidencia_detalle = incidencia, detalle[:2000]
        fila.save(update_fields=["incidencia", "incidencia_detalle"])


def normalizar_acuse(tipo: str, data: dict, bandeja) -> list:
    """Solo lo que salió de esta bandeja: los webhooks son por cuenta. Rebote y queja también se anotan en el correo, porque
    `Mensaje.estado` no retrocede y un rebote tardío sobre un `entregado` se perdería."""
    email_id = str(data.get("email_id") or "")
    if not email_id or direccion_de(bandeja) not in direcciones_de([data.get("from") or ""]):
        return []
    fila, _ = CorreoDeMensaje.objects.get_or_create(bandeja=bandeja, id_externo=email_id[:255])
    reportado = next(iter(ids_de(data.get("message_id"))), "")
    if reportado and reportado != fila.message_id_proveedor:
        fila.message_id_proveedor = reportado
        fila.save(update_fields=["message_id_proveedor"])
    destino = next(iter(data.get("to") or []), "")
    rebote = data.get("bounce") if isinstance(data.get("bounce"), dict) else {}
    error = ""
    if tipo == "email.bounced":
        error = limpiar(rebote.get("message")) or "El correo rebotó."
        _anotar_incidencia(fila, Incidencia.REBOTE, error)
        if str(rebote.get("type")).lower() == "permanent":
            suprimir(bandeja, destino, MotivoSupresion.REBOTE, error)
    elif tipo == "email.complained":
        error = "El destinatario lo marcó como spam."
        _anotar_incidencia(fila, Incidencia.QUEJA, error)
        suprimir(bandeja, destino, MotivoSupresion.QUEJA, error)
    elif tipo == "email.suppressed":
        error = "Resend tiene suprimida esta dirección."
        suprimir(bandeja, destino, MotivoSupresion.PROVEEDOR, error)
    elif tipo == "email.failed":
        falla = data.get("failed") if isinstance(data.get("failed"), dict) else {}
        error = limpiar(falla.get("reason")) or "Resend no pudo mandarlo."
    return [canales.EstadoNormalizado(id_externo=email_id, estado=ESTADOS[tipo], error=error)]
