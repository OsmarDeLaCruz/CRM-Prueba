"""El canal: lo que la bandeja le pide a Instagram. El núcleo no sabe de 24 horas ni de comentarios: lee `capacidades` y
pregunta a `ventana`. Lo que Meta documenta está citado en el docstring del paquete."""

import inspect
import logging
from urllib.parse import urlsplit

from django.db.models import Q
from django.utils import timezone

from djangom.adjuntos import servicios as adjuntos
from djangom.bandeja import canales
from djangom.bandeja.models import Direccion, EstadoEntrega, TipoMensaje
from djangom.conf import ajuste
from djangom.meta import graph, tokens
from djangom.meta.webhook import CABECERA_FIRMA, firma_valida

from . import login, normalizar
from .apps import SLUG
from .models import PREFIJO_HILO, ComentarioInstagram, comentario_de

log = logging.getLogger(__name__)

MB = 1024 * 1024
MAX_BYTES_TEXTO = 1000
TIPOS_MEDIO = {TipoMensaje.IMAGEN: "image", TipoMensaje.VIDEO: "video", TipoMensaje.AUDIO: "audio",
               TipoMensaje.DOCUMENTO: "file"}  # fmt: skip
MIME_ADMITIDOS = {TipoMensaje.IMAGEN: ("image/png", "image/jpeg"), TipoMensaje.DOCUMENTO: ("application/pdf",)}
VIGENCIA_URL_SEG = 900


class EnvioInvalido(Exception):
    """El mensaje no se puede mandar así, por más veces que se intente."""


def _cuenta_ig(bandeja) -> str:
    ig_id = str(bandeja.config.get("ig_id") or "")
    if not ig_id:
        raise EnvioInvalido("La bandeja no tiene `ig_id`: conéctala primero.")
    return ig_id


def _vigencia_url() -> int:
    valor = ajuste("CANAL_INSTAGRAM_MEDIOS_URL", False)
    if valor is True:
        return VIGENCIA_URL_SEG
    if isinstance(valor, int) and valor > 0:
        return valor
    raise EnvioInvalido(
        "Para mandar archivos, Instagram baja el medio de una URL https pública: usa un storage de adjuntos que la dé y activa "
        "DJANGOM['CANAL_INSTAGRAM_MEDIOS_URL']."
    )


def _url_medio(archivo) -> str:
    """Instagram Login baja el medio de una URL: se le pide al storage de `adjuntos`, una por intento, así que una URL firmada
    nunca queda vieja para un reintento. `expire` es el nombre en S3 y Azure de django-storages; los demás usan su propia
    vigencia. Se pregunta por la firma para no depender de esos paquetes."""
    vigencia = _vigencia_url()
    campo = archivo.archivo
    extra = {"expire": vigencia} if "expire" in inspect.signature(campo.storage.url).parameters else {}
    try:
        url = str(campo.storage.url(campo.name, **extra) or "")
    except (NotImplementedError, ValueError):
        url = ""
    partes = urlsplit(url)
    if partes.scheme != "https" or not partes.hostname:
        raise EnvioInvalido("El storage de adjuntos no da una URL https absoluta, y Meta no podría bajar el archivo.")
    return url


def _armar_medio(mensaje) -> dict:
    archivo = adjuntos.adjuntos_de(mensaje).first()
    if archivo is None:
        raise EnvioInvalido("El mensaje no tiene su archivo.")
    if mensaje.cuerpo:
        raise EnvioInvalido("Instagram no admite texto junto a un archivo: mándalo en otro mensaje.")
    admitidos = MIME_ADMITIDOS.get(mensaje.tipo)
    if admitidos and archivo.mime not in admitidos:
        raise EnvioInvalido(f"Instagram no manda archivos {archivo.mime} de tipo {mensaje.tipo}; admite {', '.join(admitidos)}.")
    return {"attachment": {"type": TIPOS_MEDIO[mensaje.tipo], "payload": {"url": _url_medio(archivo)}}}


def _armar(mensaje, comentario) -> dict:
    if mensaje.tipo in TIPOS_MEDIO:
        if comentario is not None:
            raise EnvioInvalido("Una respuesta privada solo puede ser texto.")
        contenido = _armar_medio(mensaje)
    else:
        if len(mensaje.cuerpo.encode()) > MAX_BYTES_TEXTO:
            raise EnvioInvalido(f"Instagram admite hasta {MAX_BYTES_TEXTO} bytes de texto; con acentos caben menos caracteres.")
        contenido = {"text": mensaje.cuerpo}
    if comentario is not None:
        return {"recipient": {"comment_id": comentario.id_externo}, "message": contenido}
    cuerpo = {"recipient": {"id": mensaje.conversacion.identidad.id_externo}, "message": contenido}
    if mensaje.id_respuesta_a:
        cuerpo["reply_to"] = {"mid": mensaje.id_respuesta_a}
    return cuerpo


def _tomar_comentario(mensaje) -> ComentarioInstagram | None:
    """El candado de una sola respuesta privada, aunque dos trabajos lleguen a la vez. Un reintento del mismo mensaje
    lo vuelve a tomar: es el mismo envío."""
    if not mensaje.conversacion.hilo_externo:
        return None
    comentario = comentario_de(mensaje.conversacion)
    if comentario is None:
        raise EnvioInvalido("No hay registro de ese comentario.")
    if comentario.cierra_en <= timezone.now():
        raise EnvioInvalido("Pasaron los 7 días para responder ese comentario en privado.")
    libre = Q(respuesta__isnull=True) | Q(respuesta=mensaje)
    if not ComentarioInstagram.objects.filter(libre, pk=comentario.pk).update(respuesta=mensaje):
        raise EnvioInvalido("Ese comentario ya tiene su respuesta privada: Instagram admite una sola.")
    return comentario


def _soltar_comentario(comentario, mensaje) -> None:
    if comentario is not None:
        ComentarioInstagram.objects.filter(pk=comentario.pk, respuesta=mensaje).update(respuesta=None)


class CanalInstagram(canales.Canal):
    slug = SLUG
    nombre = "Instagram"
    capacidades = canales.Capacidades(
        tipos={TipoMensaje.TEXTO: MAX_BYTES_TEXTO, TipoMensaje.IMAGEN: 8 * MB, TipoMensaje.VIDEO: 25 * MB,
               TipoMensaje.AUDIO: 25 * MB, TipoMensaje.DOCUMENTO: 25 * MB},
        adjuntos_por_mensaje=1, plantillas=False, ventana_horas=24, iniciar_conversacion=False, acuses_entrega=False,
        acuses_lectura=True, hilos=True, responder_a=True,
    )  # fmt: skip

    def verificar_webhook(self, request, bandeja) -> bool:
        return firma_valida(request.body, request.headers.get(CABECERA_FIRMA))

    def normalizar(self, payload, bandeja) -> list:
        return normalizar.normalizar(payload, bandeja)

    def ventana(self, conversacion) -> canales.Ventana:
        """Un DM, por `capacidades`. Un comentario tiene 7 días y una sola respuesta. Un fallido no la gasta, salvo que no se
        sepa si salió: entonces el candado sigue tomado y lo que queda es `bandeja.reintentar` ese mismo mensaje."""
        if not conversacion.hilo_externo:
            return super().ventana(conversacion)
        comentario = comentario_de(conversacion)
        if comentario is None:
            return canales.Ventana(abierta=False)
        salientes = conversacion.mensajes.filter(direccion=Direccion.SALIENTE).exclude(estado=EstadoEntrega.FALLIDO)
        abierta = comentario.cierra_en > timezone.now() and comentario.respuesta_id is None and not salientes.exists()
        return canales.Ventana(abierta=abierta, cierra_en=comentario.cierra_en)

    def solo_personas(self, conversacion) -> str:
        if conversacion.hilo_externo.startswith(PREFIJO_HILO):
            return "Meta admite una sola respuesta privada por comentario: la gasta una persona, no un bot ni un agente."
        return ""

    def enviar(self, mensaje) -> canales.ResultadoEnvio:
        """Sin reintentos a ciegas: lo que pudo haber entrado (un 5xx, un corte) espera CANAL_INSTAGRAM_ESPERA_AMBIGUA, para que
        llegue antes el eco que lo confirma. Solo un rechazo cierto suelta la respuesta privada."""
        ambigua = int(ajuste("CANAL_INSTAGRAM_ESPERA_AMBIGUA", 120))
        cuenta, comentario = None, None
        try:
            cuenta = tokens.cuenta_de(mensaje.bandeja.credencial)
            ig_id = _cuenta_ig(mensaje.bandeja)
            comentario = _tomar_comentario(mensaje)
            cuerpo = _armar(mensaje, comentario)
            respuesta = login.cliente(cuenta).pedir("POST", f"{ig_id}/messages", json=cuerpo, idempotente=False)
        except (EnvioInvalido, tokens.CuentaDesconocida, tokens.LlaveInvalida) as error:
            _soltar_comentario(comentario, mensaje)
            return canales.ResultadoEnvio.definitivo(str(error))
        except graph.TokenInvalido as error:
            _soltar_comentario(comentario, mensaje)
            tokens.marcar_invalido(cuenta, error)
            return canales.ResultadoEnvio.definitivo(str(error))
        except graph.LimiteDeTasa as error:
            return canales.ResultadoEnvio.reintentar(str(error), espera_segundos=error.espera_segundos)
        except graph.ErrorTransitorio as error:
            return canales.ResultadoEnvio.reintentar(str(error), espera_segundos=ambigua)
        except graph.ErrorDeRed as error:
            return canales.ResultadoEnvio.reintentar(str(error), espera_segundos=ambigua if error.ambiguo else 0)
        except graph.ErrorGraph as error:
            _soltar_comentario(comentario, mensaje)
            return canales.ResultadoEnvio.definitivo(str(error))
        mid = respuesta.get("message_id") if isinstance(respuesta, dict) else None
        if not mid:
            return canales.ResultadoEnvio.reintentar("Meta aceptó sin dar id de mensaje.", espera_segundos=ambigua)
        return canales.ResultadoEnvio.enviado(str(mid))

    def descargar_adjunto(self, adjunto) -> bytes:
        """Sin token: es un enlace firmado de CDN, y así no viaja a ningún host. Instagram no documenta cómo pedir otro: si
        caducó, el error sube y la bandeja deja el adjunto fallido con su motivo."""
        if not adjunto.url_externa:
            raise graph.MedioCaducado("Instagram no dio la URL de este medio.")
        tope = int(ajuste("CANAL_INSTAGRAM_MEDIO_MAX_MB", 25)) * MB
        contenido, tipo = graph.Graph().bajar(adjunto.url_externa, tope_bytes=tope)
        adjunto.mime = (tipo or "").split(";")[0].strip()[:100]  # la bandeja saca de aquí la extensión del archivo
        return contenido

    def ping(self, bandeja) -> canales.Salud:
        cuenta = tokens.cuenta_de(bandeja.credencial)
        try:
            datos = login.de_la_cuenta(login.cliente(cuenta))
        except graph.TokenInvalido as error:
            tokens.marcar_invalido(cuenta, error)
            return canales.Salud(False, str(error))
        if str(datos.get("user_id") or "") != str(bandeja.config.get("ig_id") or ""):
            return canales.Salud(False, "El token es de otra cuenta de Instagram.")
        return canales.Salud(True, f"@{datos.get('username', '')}")
