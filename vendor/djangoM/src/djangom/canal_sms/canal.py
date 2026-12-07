"""El canal SMS de Twilio. Entrada: formulario firmado (`X-Twilio-Signature`) con mensajes y estados en el mismo URL.
Salida: Messages API (`cliente.py`). La identidad de la persona es su teléfono normalizado."""

import logging
from urllib.parse import parse_qsl

from django.core.exceptions import ValidationError
from django.db import transaction
from django.urls import NoReverseMatch, reverse

from djangom.bandeja import canales
from djangom.bandeja.models import EstadoEntrega, TipoMensaje
from djangom.conf import ajuste
from djangom.texto import validar_telefono

from . import cliente, firma, reglas, segmentos
from .models import BajaSms

log = logging.getLogger(__name__)

TEXTO_MAXIMO = 1600  # límite de `Body` en la API de Messages
ESTADOS = {
    "sent": EstadoEntrega.ENVIADO,
    "delivered": EstadoEntrega.ENTREGADO,
    "undelivered": EstadoEntrega.FALLIDO,
    "failed": EstadoEntrega.FALLIDO,
}
ERROR_BAJA = 21610  # «el destinatario canceló la recepción»


def _formulario(cuerpo: bytes) -> dict:
    return dict(parse_qsl(cuerpo.decode("utf-8", "replace"), keep_blank_values=True))


def _es_estado(p: dict) -> bool:
    return "MessageStatus" in p and "Body" not in p


class CanalSms(canales.Canal):
    slug = "sms"
    nombre = "SMS"
    capacidades = canales.Capacidades(
        tipos={"texto": TEXTO_MAXIMO}, adjuntos_por_mensaje=0, iniciar_conversacion=True, acuses_entrega=True
    )

    def url_de_firma(self, request, bandeja) -> str:
        """El URL que Twilio firmó: el público (detrás de un proxy, el que ve Django no es ese)."""
        origen = reglas.origen_publico(bandeja)
        return origen + request.get_full_path() if origen else request.build_absolute_uri()

    def verificar_webhook(self, request, bandeja) -> bool:
        token = canales.credenciales_de(bandeja).get("auth_token", "")
        return firma.es_valida(token, self.url_de_firma(request, bandeja), request.body,
                               request.headers.get("X-Twilio-Signature", ""))  # fmt: skip

    def id_evento(self, request, cuerpo):
        p = _formulario(cuerpo)
        sid = p.get("MessageSid") or p.get("SmsSid")
        if not sid:
            return super().id_evento(request, cuerpo)
        return f"st:{sid}:{p.get('MessageStatus', '')}" if _es_estado(p) else f"in:{sid}"

    def decodificar(self, cuerpo):
        return _formulario(cuerpo)

    def normalizar(self, payload, bandeja):
        sid = payload.get("MessageSid") or payload.get("SmsSid") or ""
        if not sid:
            return []
        if _es_estado(payload):
            return self._estado(payload, bandeja, sid)
        return self._entrante(payload, bandeja, sid)

    def _estado(self, p, bandeja, sid):
        estado = ESTADOS.get(p["MessageStatus"].lower())
        if estado is None:
            return []  # queued, accepted, sending: nada que avanzar
        codigo = p.get("ErrorCode", "")
        if codigo == str(ERROR_BAJA) and (telefono := reglas.telefono_de(p.get("To", ""))):
            BajaSms.objects.get_or_create(bandeja=bandeja, telefono=telefono, defaults={"motivo": "twilio"})
        error = f"Twilio {codigo}" if codigo and estado == EstadoEntrega.FALLIDO else ""
        return [canales.EstadoNormalizado(id_externo=sid, estado=estado, error=error)]

    def _entrante(self, p, bandeja, sid):
        origen = p.get("From", "")
        telefono = reglas.telefono_de(origen)
        if origen.lower().startswith("whatsapp:") or not telefono:
            log.info("SMS %s de un remitente sin teléfono responsable (%r): se ignora.", sid, origen[:20])
            return []
        accion = reglas.palabra_clave(p.get("Body", ""))
        if p.get("OptOutType", "").upper() == "STOP":
            accion = "baja"
        if accion == "baja":
            BajaSms.objects.get_or_create(bandeja=bandeja, telefono=telefono, defaults={"motivo": "stop"})
        elif accion == "alta":
            BajaSms.objects.filter(bandeja=bandeja, telefono=telefono).delete()
        cuerpo = p.get("Body", "")
        if not cuerpo and int(p.get("NumMedia") or 0) > 0:
            cuerpo = "[Medio no admitido por este canal]"
        return [canales.EntranteNormalizado(id_externo=sid, id_identidad=telefono, telefono=telefono, cuerpo=cuerpo)]

    def normalizar_identidad(self, id_externo, bandeja):
        """La forma de `reglas.telefono_de`, la misma que da `_entrante` al remitente."""
        try:
            return validar_telefono(id_externo)
        except ValidationError as error:
            raise ValidationError({"id_externo": error.messages}) from None

    def ventana(self, conversacion):
        if reglas.esta_de_baja(conversacion.bandeja, reglas.telefono_de(conversacion.identidad.id_externo)):
            return canales.Ventana(abierta=False)
        if reglas.tope_alcanzado(conversacion):
            return canales.Ventana(abierta=False)
        return canales.Ventana()

    def _datos(self, mensaje, destino: str) -> dict | str:
        """Los campos del POST, o el motivo (texto) por el que este mensaje no puede salir."""
        bandeja = mensaje.bandeja
        config = bandeja.config or {}
        datos = {"To": f"+{destino}", "Body": mensaje.cuerpo}
        if config.get("servicio_mensajeria"):
            datos["MessagingServiceSid"] = config["servicio_mensajeria"]
        elif config.get("numero"):
            datos["From"] = config["numero"]
        else:
            return "La bandeja no tiene `numero` ni `servicio_mensajeria` en su config."
        origen = reglas.origen_publico(bandeja)
        try:
            ruta = reverse("djangom_bandeja:webhook", args=[bandeja.clave])
        except NoReverseMatch:
            ruta = ""
        if origen and ruta:
            datos["StatusCallback"] = origen + ruta
        return datos

    def enviar(self, mensaje):
        destino = reglas.telefono_de(mensaje.conversacion.identidad.id_externo)
        if not destino:
            return canales.ResultadoEnvio.definitivo("El número de la conversación no es un teléfono válido.")
        if mensaje.tipo != TipoMensaje.TEXTO or not mensaje.cuerpo.strip():
            return canales.ResultadoEnvio.definitivo("Este canal solo manda texto.")
        if reglas.esta_de_baja(mensaje.bandeja, destino):
            return canales.ResultadoEnvio.definitivo("El número pidió no recibir más SMS (STOP).")
        tope = reglas.tope_de(mensaje.bandeja)
        if reglas.tope_alcanzado(mensaje.conversacion, antes_de_pk=mensaje.pk):
            return canales.ResultadoEnvio.definitivo(f"Tope de {tope} SMS por conversación y día alcanzado.")
        maximo = int(ajuste("CANAL_SMS_SEGMENTOS_MAX", 10))
        if segmentos.contar(mensaje.cuerpo)["segmentos"] > maximo:
            return canales.ResultadoEnvio.definitivo(f"El mensaje pasa de {maximo} segmentos y cobraría de más.")
        datos = self._datos(mensaje, destino)
        if isinstance(datos, str):
            return canales.ResultadoEnvio.definitivo(datos)
        resultado, codigo = cliente.enviar(canales.credenciales_de(mensaje.bandeja), datos)
        if codigo == ERROR_BAJA:
            with transaction.atomic():
                BajaSms.objects.get_or_create(bandeja=mensaje.bandeja, telefono=destino, defaults={"motivo": "twilio"})
        return resultado

    def descargar_adjunto(self, adjunto):
        raise NotImplementedError("El canal SMS no maneja medios.")

    def ping(self, bandeja):
        return canales.Salud(*cliente.ping(canales.credenciales_de(bandeja)))
