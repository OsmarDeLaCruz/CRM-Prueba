"""La clase `Canal` del correo. Lo que se puede mandar lo limita Resend: 40 MB por correo ya en base64."""

from django.core.exceptions import ImproperlyConfigured, ValidationError
from svix.webhooks import Webhook, WebhookVerificationError

from djangom.adjuntos import servicios as adjuntos
from djangom.bandeja import canales

from . import cabeceras, entrante, resend, saliente

TOPE_ARCHIVO = 25 * 1024 * 1024


class CanalCorreo(canales.Canal):
    slug = "correo"
    nombre = "Correo"
    capacidades = canales.Capacidades(
        tipos={"texto": None, "imagen": TOPE_ARCHIVO, "video": TOPE_ARCHIVO, "audio": TOPE_ARCHIVO,
               "documento": TOPE_ARCHIVO},
        adjuntos_por_mensaje=10, iniciar_conversacion=True, acuses_entrega=True, hilos=True, responder_a=True,
    )  # fmt: skip

    def normalizar_identidad(self, id_externo, bandeja) -> str:
        """La llave de `cabeceras.normalizar_direccion`, la misma que da la entrada al remitente autenticado."""
        normal = cabeceras.normalizar_direccion(id_externo)
        if not normal:
            raise ValidationError({"id_externo": "Esa dirección de correo no es válida."})
        return normal

    def verificar_webhook(self, request, bandeja) -> bool:
        secreto = canales.credenciales_de(bandeja).get("secreto_webhook")
        if not secreto:
            return False
        try:
            Webhook(secreto).verify(request.body, dict(request.headers))
        except (WebhookVerificationError, ValueError):
            return False
        return True

    def id_evento(self, request, cuerpo: bytes) -> str:
        """`svix-id` no cambia entre reintentos del mismo evento; `svix-timestamp`, sí."""
        return request.headers.get("svix-id") or super().id_evento(request, cuerpo)

    def sin_verificar(self, identidad) -> str:
        if not cabeceras.es_sin_autenticar(identidad.id_externo):
            return ""
        return "Este correo no pasó la autenticación: revísalo y lígalo a su contacto con canal_correo.ligar_conversacion."

    def normalizar(self, payload, bandeja) -> list:
        tipo, data = payload.get("type"), payload.get("data") or {}
        if tipo == "email.received":
            return entrante.normalizar(data, bandeja, canales.credenciales_de(bandeja))
        if tipo in saliente.ESTADOS:
            return saliente.normalizar_acuse(tipo, data, bandeja)
        return []

    def enviar(self, mensaje) -> canales.ResultadoEnvio:
        return saliente.enviar(mensaje, canales.credenciales_de(mensaje.bandeja))

    def descargar_adjunto(self, adjunto) -> bytes:
        email_id, _, adjunto_id = adjunto.id_externo.partition("/")
        credenciales = canales.credenciales_de(adjunto.mensaje.bandeja)
        return resend.bajar_adjunto(email_id, adjunto_id, credenciales, adjuntos.maximo_bytes())

    def ping(self, bandeja) -> canales.Salud:
        credenciales = canales.credenciales_de(bandeja)
        try:
            entrante.direccion_de(bandeja)
        except ImproperlyConfigured as error:
            return canales.Salud(False, str(error))
        if not credenciales.get("api_key") or not credenciales.get("secreto_webhook"):
            return canales.Salud(False, "Faltan api_key o secreto_webhook en la credencial.")
        try:
            resend.ping(credenciales)
        except Exception as error:
            return canales.Salud(False, f"Resend no respondió: {type(error).__name__}")
        return canales.Salud(True, "Resend responde.")
