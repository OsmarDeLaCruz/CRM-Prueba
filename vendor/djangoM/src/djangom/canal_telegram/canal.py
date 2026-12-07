"""El canal Telegram sobre la interfaz `Canal`. Sin estado: lo de cada cuenta sale de `credenciales_de(bandeja)`."""

import hmac
import json
import logging

from django.core.exceptions import ValidationError

from djangom.adjuntos import servicios as adjuntos
from djangom.bandeja import canales
from djangom.bandeja.models import TipoMensaje

from . import actualizaciones, cliente, estados
from .models import EstadoChat

log = logging.getLogger(__name__)

SLUG = "telegram"
MB = 1024 * 1024
# La Bot API limita el pie aparte del texto. Partirlo en dos envíos duplicaría el archivo si falla el segundo.
LIMITE_PIE = 1024
SIN_CERTEZA = (
    "No se sabe si llegó: Telegram no tiene llave de idempotencia y reintentar puede duplicarlo. Revisa el chat y, si no "
    "llegó, reinténtalo a mano."
)
# (método, campo) según lo que la API dice que muestra bien; lo demás va como documento, que admite cualquier archivo.
_POR_MIME = {
    "image/jpeg": ("sendPhoto", "photo"),
    "image/png": ("sendPhoto", "photo"),
    "image/webp": ("sendPhoto", "photo"),
    "video/mp4": ("sendVideo", "video"),
    "audio/mpeg": ("sendAudio", "audio"),
    "audio/mp4": ("sendAudio", "audio"),
    "audio/x-m4a": ("sendAudio", "audio"),
    "audio/ogg": ("sendVoice", "voice"),
}
_DOCUMENTO = ("sendDocument", "document")


def metodo_de(mime: str) -> tuple[str, str]:
    return _POR_MIME.get((mime or "").split(";")[0].strip().lower(), _DOCUMENTO)


def _credencial(bandeja, nombre: str) -> str:
    return str(canales.credenciales_de(bandeja).get(nombre) or "")


def cliente_de(bandeja) -> cliente.Cliente:
    return cliente.Cliente(_credencial(bandeja, "token"))


def _respuesta_a(mensaje, chat: str) -> dict | None:
    """A qué mensaje responde, si es de este chat. `allow_sending_without_reply`: que el original se haya borrado no es
    razón para perder la respuesta."""
    dueno, _, resto = mensaje.id_respuesta_a.partition(":")
    numero = resto.partition(":")[0]
    if dueno != chat or not numero.isdecimal():
        return None
    return {"message_id": int(numero), "allow_sending_without_reply": True}


class CanalTelegram(canales.Canal):
    slug = SLUG
    nombre = "Telegram"
    capacidades = canales.Capacidades(
        tipos={"texto": 4096, "imagen": 10 * MB, "video": 50 * MB, "audio": 50 * MB, "documento": 50 * MB},
        adjuntos_por_mensaje=1, plantillas=False, ventana_horas=None, iniciar_conversacion=False,
        acuses_entrega=False, acuses_lectura=False, hilos=False, responder_a=True,
    )  # fmt: skip

    def verificar_webhook(self, request, bandeja) -> bool:
        esperado = _credencial(bandeja, "secreto_webhook")
        if not esperado:
            log.warning("Telegram: la bandeja %s no tiene `secreto_webhook`: su webhook no acepta nada.", bandeja.pk)
            return False
        recibido = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
        return hmac.compare_digest(esperado.encode(), recibido.encode())

    def id_evento(self, request, cuerpo: bytes) -> str:
        """`update_id` es lo que Telegram repite al reenviar. Un cuerpo ilegible cae al hash y queda guardado con su error
        al procesarlo, en vez de un 500 que Telegram reintentaría 24 horas."""
        try:
            update_id = json.loads(cuerpo).get("update_id")
        except (ValueError, AttributeError):
            update_id = None
        return str(update_id) if update_id is not None else super().id_evento(request, cuerpo)

    def normalizar(self, payload, bandeja) -> list:
        """`procesar` llama aquí dentro de su transacción y se puede repetir: los cambios de estado de chat revierten con
        el resto y no se aplican dos veces."""
        update_id = payload.get("update_id")
        if "my_chat_member" in payload:
            self._miembro(payload["my_chat_member"], bandeja, update_id)
            return []
        mensaje, editado = payload.get("message"), False
        if mensaje is None:
            mensaje, editado = payload.get("edited_message"), True
        if mensaje is None:
            log.info("Telegram: update %s de la bandeja %s sin nada que atender (%s).", update_id, bandeja.pk,
                     ",".join(sorted(k for k in payload if k != "update_id")))  # fmt: skip
            return []
        chat = mensaje["chat"]
        if chat.get("type") != "private":
            self._ignorar_grupo(chat, bandeja, update_id)
            return []
        if not editado:
            # Mientras un chat está bloqueado no entra nada nuevo: un mensaje prueba que ya se le puede contestar.
            estados.aplicar(bandeja, str(chat["id"]), EstadoChat.ACTIVO, momento=actualizaciones.fecha(mensaje.get("date")),
                            motivo="La persona volvió a escribir.")  # fmt: skip
        return [actualizaciones.entrante(mensaje, update_id=update_id, editado=editado)]

    @staticmethod
    def _ignorar_grupo(chat: dict, bandeja, update_id) -> None:
        log.warning("Telegram: update %s de la bandeja %s ignorado: el chat %s es de tipo «%s» y solo se atienden chats "
                    "privados.", update_id, bandeja.pk, chat.get("id"), chat.get("type"))  # fmt: skip

    def _miembro(self, cambio: dict, bandeja, update_id) -> None:
        """En un chat privado, este update solo llega cuando la persona bloquea o desbloquea el bot."""
        chat = cambio["chat"]
        if chat.get("type") != "private":
            self._ignorar_grupo(chat, bandeja, update_id)
            return
        status = (cambio.get("new_chat_member") or {}).get("status")
        estado = {"kicked": EstadoChat.BLOQUEADO, "member": EstadoChat.ACTIVO}.get(status)
        if estado is None:
            log.info("Telegram: my_chat_member con estado %r en la bandeja %s, sin efecto.", status, bandeja.pk)
            return
        estados.aplicar(bandeja, str(chat["id"]), estado, momento=actualizaciones.fecha(cambio.get("date")),
                        motivo=f"my_chat_member: {status}")  # fmt: skip

    def ventana(self, conversacion) -> canales.Ventana:
        """Telegram no tiene plazo: la única puerta cerrada es un chat que bloqueó el bot o ya no existe."""
        if estados.cerrado(conversacion.bandeja_id, conversacion.identidad.id_externo):
            return canales.Ventana(abierta=False)
        return canales.Ventana()

    def enviar(self, mensaje) -> canales.ResultadoEnvio:
        # `_reclamar` suma el intento y un intento fallido deja su error: sin error, el anterior murió a media llamada.
        if mensaje.intentos > 1 and not mensaje.error:
            return canales.ResultadoEnvio.definitivo(SIN_CERTEZA)
        chat = mensaje.conversacion.identidad.id_externo
        try:
            enviado = self._mandar(mensaje, chat)
        except cliente.ErrorTelegram as error:
            return self._resultado_de(error, mensaje.bandeja, chat)
        numero = enviado.get("message_id") if isinstance(enviado, dict) else None
        return canales.ResultadoEnvio.enviado(actualizaciones.id_de(chat, numero) if numero else "")

    def _mandar(self, mensaje, chat: str):
        api = cliente_de(mensaje.bandeja)
        respuesta_a = _respuesta_a(mensaje, chat)
        if mensaje.tipo == TipoMensaje.TEXTO:
            cuerpo = {"chat_id": chat, "text": mensaje.cuerpo}
            if respuesta_a:
                cuerpo["reply_parameters"] = respuesta_a
            return api.llamar("sendMessage", cuerpo=cuerpo)
        adjunto = adjuntos.adjuntos_de(mensaje).first()
        if adjunto is None:
            raise cliente.ErrorTelegram(f"Telegram no sabe mandar un mensaje de tipo {mensaje.tipo} sin archivo.")
        if len(mensaje.cuerpo) > LIMITE_PIE:
            raise cliente.ErrorTelegram(f"El pie de un archivo admite hasta {LIMITE_PIE} caracteres: manda el texto aparte.")
        metodo, campo = metodo_de(adjunto.mime)
        datos = {"chat_id": chat}
        if mensaje.cuerpo:
            datos["caption"] = mensaje.cuerpo
        if respuesta_a:
            datos["reply_parameters"] = json.dumps(respuesta_a)
        with adjunto.archivo.open("rb") as archivo:
            return api.llamar(metodo, data=datos, files={campo: (adjunto.nombre, archivo, adjunto.mime)})

    @staticmethod
    def _resultado_de(error: cliente.ErrorTelegram, bandeja, chat: str) -> canales.ResultadoEnvio:
        texto = str(error)
        if error.retry_after:
            return canales.ResultadoEnvio.reintentar(texto, espera_segundos=error.retry_after)
        if error.sin_certeza:
            return canales.ResultadoEnvio.definitivo(f"{SIN_CERTEZA} ({texto})")
        if error.de_red or (error.codigo or 0) >= 500:
            return canales.ResultadoEnvio.reintentar(texto)
        if error.codigo == 403:
            minusculas = texto.lower()
            if "blocked" in minusculas:
                estados.aplicar(bandeja, chat, EstadoChat.BLOQUEADO, motivo=texto)
            elif "deactivated" in minusculas:
                estados.aplicar(bandeja, chat, EstadoChat.DESACTIVADO, motivo=texto)
        return canales.ResultadoEnvio.definitivo(texto)

    def descargar_adjunto(self, adjunto) -> bytes:
        """Una falla de red se propaga y `salida.descargar_uno` reintenta; lo que nunca va a bajar es ValidationError.

        shortcut: un 429 en la descarga gasta un intento y no espera `retry_after`, porque `AdjuntoDeMensaje` no tiene
        próximo intento y el barrido corre cada minuto; mejorarlo si Telegram llega a limitar `getFile` en uso real."""
        if not adjunto.id_externo:
            raise ValidationError("El adjunto no tiene `file_id`.")
        api = cliente_de(adjunto.mensaje.bandeja)
        try:
            info = api.llamar("getFile", cuerpo={"file_id": adjunto.id_externo})
            ruta = (info or {}).get("file_path")
            if not ruta:
                raise cliente.ErrorTelegram("getFile no devolvió la ruta del archivo.")
            return api.descargar(ruta)
        except cliente.ErrorTelegram as error:
            if not (error.codigo == 413 or (error.codigo == 400 and "too big" in str(error).lower())):
                raise
        raise ValidationError(f"Telegram solo deja descargar hasta {cliente.MAXIMO_DESCARGA // MB} MB.")

    def ping(self, bandeja) -> canales.Salud:
        try:
            yo = cliente_de(bandeja).llamar("getMe") or {}
        except cliente.ErrorTelegram as error:
            return canales.Salud(False, str(error))
        return canales.Salud(True, f"@{yo.get('username', '')} ({yo.get('id', '')})")
