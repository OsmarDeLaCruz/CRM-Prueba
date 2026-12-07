"""El canal: lo que la bandeja le pide a WhatsApp. El núcleo no sabe de 24 horas ni de límites: los lee de `capacidades`."""

import logging
from urllib.parse import quote

from django.core.exceptions import ValidationError

from djangom.adjuntos import servicios as adjuntos
from djangom.bandeja import canales
from djangom.bandeja.models import TipoMensaje
from djangom.conf import ajuste
from djangom.meta import graph, tokens
from djangom.meta.webhook import CABECERA_FIRMA, firma_valida

from . import identidades, normalizar, plantillas
from .models import APROBADA

log = logging.getLogger(__name__)

MB = 1024 * 1024
TIPOS_MEDIO = {TipoMensaje.IMAGEN: "image", TipoMensaje.VIDEO: "video", TipoMensaje.AUDIO: "audio",
               TipoMensaje.DOCUMENTO: "document"}  # fmt: skip
CON_TITULO = {TipoMensaje.IMAGEN, TipoMensaje.VIDEO, TipoMensaje.DOCUMENTO}
MAX_TITULO = 1024
CATEGORIA_AUTENTICACION = "AUTHENTICATION"


class EnvioInvalido(Exception):
    """El mensaje no se puede mandar así, por más veces que se intente."""


def _destino(identidad, *, exige_telefono: bool = False) -> dict:
    """`recipient` para un BSUID, `to` para un teléfono. Solo la plantilla de autenticación exige teléfono."""
    id_externo = identidad.id_externo
    if not identidades.es_bsuid(id_externo):
        return {"to": id_externo}
    if exige_telefono:
        if not identidad.telefono:
            raise EnvioInvalido("Una plantilla de autenticación necesita el teléfono, y de esta persona solo hay BSUID.")
        return {"to": identidad.telefono}
    return {"recipient": id_externo}


class CanalWhatsapp(canales.Canal):
    slug = plantillas.SLUG
    nombre = "WhatsApp"
    capacidades = canales.Capacidades(
        tipos={TipoMensaje.TEXTO: 4096, TipoMensaje.IMAGEN: 5 * MB, TipoMensaje.VIDEO: 16 * MB, TipoMensaje.AUDIO: 16 * MB,
               TipoMensaje.DOCUMENTO: 100 * MB},
        adjuntos_por_mensaje=1, plantillas=True, ventana_horas=24, iniciar_conversacion=True, acuses_entrega=True,
        acuses_lectura=True, responder_a=True,
    )  # fmt: skip

    def verificar_webhook(self, request, bandeja) -> bool:
        return firma_valida(request.body, request.headers.get(CABECERA_FIRMA))

    def normalizar(self, payload, bandeja) -> list:
        return normalizar.normalizar(payload, bandeja)

    def normalizar_identidad(self, id_externo, bandeja) -> str:
        return identidades.destino_de(bandeja, id_externo, campo="id_externo")

    def _numero(self, bandeja) -> str:
        numero = str(bandeja.config.get("phone_number_id") or "")
        if not numero:
            raise EnvioInvalido("La bandeja no tiene `phone_number_id`.")
        return numero

    def _armar_plantilla(self, mensaje) -> tuple[dict, bool]:
        datos = mensaje.plantilla or {}
        try:
            fila = plantillas.elegir(mensaje.bandeja, datos.get("nombre") or "", datos.get("idioma") or "")
            plantilla, _ = plantillas.armar(fila, datos.get("variables"))
        except ValidationError as error:
            raise EnvioInvalido("; ".join(error.messages)) from error
        return {"type": "template", "template": plantilla}, fila.categoria.upper() == CATEGORIA_AUTENTICACION

    def _armar_medio(self, cliente, mensaje, numero: str) -> dict:
        tipo = TIPOS_MEDIO[mensaje.tipo]
        archivo = adjuntos.adjuntos_de(mensaje).first()
        if archivo is None:
            raise EnvioInvalido("El mensaje no tiene su archivo.")
        if mensaje.cuerpo and mensaje.tipo not in CON_TITULO:
            raise EnvioInvalido("WhatsApp no admite texto junto a un audio: mándalo en otro mensaje.")
        if len(mensaje.cuerpo) > MAX_TITULO:
            raise EnvioInvalido(f"El texto junto a un archivo admite hasta {MAX_TITULO} caracteres.")
        with archivo.archivo.open("rb") as abierto:
            contenido = abierto.read()
        subido = cliente.pedir(
            "POST", f"{numero}/media", data={"messaging_product": "whatsapp", "type": archivo.mime},
            files={"file": (archivo.nombre, contenido, archivo.mime)}, idempotente=True,
        )  # fmt: skip
        medio = {"id": subido["id"]}
        if mensaje.cuerpo:
            medio["caption"] = mensaje.cuerpo
        if mensaje.tipo == TipoMensaje.DOCUMENTO:
            medio["filename"] = archivo.nombre
        return {"type": tipo, tipo: medio}

    def _armar(self, cliente, mensaje, numero: str) -> dict:
        exige_telefono = False
        if mensaje.plantilla is not None:
            contenido, exige_telefono = self._armar_plantilla(mensaje)
        elif mensaje.tipo in TIPOS_MEDIO:
            contenido = self._armar_medio(cliente, mensaje, numero)
        else:
            contenido = {"type": "text", "text": {"body": mensaje.cuerpo}}
        cuerpo = {"messaging_product": "whatsapp", "recipient_type": "individual",
                  **_destino(mensaje.conversacion.identidad, exige_telefono=exige_telefono),
                  **contenido, "biz_opaque_callback_data": str(mensaje.clave_envio)}  # fmt: skip
        if mensaje.id_respuesta_a:
            cuerpo["context"] = {"message_id": mensaje.id_respuesta_a}
        return cuerpo

    def enviar(self, mensaje) -> canales.ResultadoEnvio:
        """Sin reintentos a ciegas: lo que pudo haber entrado (un 5xx, un corte) espera CANAL_WHATSAPP_ESPERA_AMBIGUA, para
        que el acuse con `clave_envio` llegue antes y evite el duplicado."""
        ambigua = int(ajuste("CANAL_WHATSAPP_ESPERA_AMBIGUA", 120))
        cuenta = None
        try:
            cuenta = tokens.cuenta_de(mensaje.bandeja.credencial)
            numero = self._numero(mensaje.bandeja)
            cliente = tokens.graph_de(cuenta)
            cuerpo = self._armar(cliente, mensaje, numero)
            respuesta = cliente.pedir("POST", f"{numero}/messages", json=cuerpo, idempotente=False)
        except (EnvioInvalido, tokens.CuentaDesconocida, tokens.LlaveInvalida) as error:
            return canales.ResultadoEnvio.definitivo(str(error))
        except graph.TokenInvalido as error:
            tokens.marcar_invalido(cuenta, error)
            return canales.ResultadoEnvio.definitivo(str(error))
        except graph.LimiteDeTasa as error:
            return canales.ResultadoEnvio.reintentar(str(error), espera_segundos=error.espera_segundos)
        except graph.ErrorTransitorio as error:
            return canales.ResultadoEnvio.reintentar(str(error), espera_segundos=ambigua)
        except graph.ErrorDeRed as error:
            return canales.ResultadoEnvio.reintentar(str(error), espera_segundos=ambigua if error.ambiguo else 0)
        except graph.ErrorGraph as error:
            return canales.ResultadoEnvio.definitivo(str(error))
        try:
            return canales.ResultadoEnvio.enviado(respuesta["messages"][0]["id"])
        except (KeyError, IndexError, TypeError):
            return canales.ResultadoEnvio.reintentar("Meta aceptó sin dar id de mensaje.", espera_segundos=ambigua)

    def descargar_adjunto(self, adjunto) -> bytes:
        """Siempre con un enlace recién pedido. Si caduca entre pedirlo y bajarlo, se pide otro una vez, como dice Meta.
        Un error sube y la bandeja reintenta; pasados 7 días, Meta ya no tiene el medio."""
        bandeja = adjunto.mensaje.bandeja
        cuenta = tokens.cuenta_de(bandeja.credencial)
        tope = int(ajuste("CANAL_WHATSAPP_MEDIO_MAX_MB", 100)) * MB
        try:
            cliente = tokens.graph_de(cuenta)
            ruta = quote(adjunto.id_externo, safe="")
            params = {"phone_number_id": self._numero(bandeja)}
            try:
                return cliente.bajar(cliente.pedir("GET", ruta, params=params)["url"], tope_bytes=tope)[0]
            except graph.MedioCaducado:
                return cliente.bajar(cliente.pedir("GET", ruta, params=params)["url"], tope_bytes=tope)[0]
        except graph.TokenInvalido as error:
            tokens.marcar_invalido(cuenta, error)
            raise

    def ping(self, bandeja) -> canales.Salud:
        cuenta = tokens.cuenta_de(bandeja.credencial)
        try:
            datos = tokens.graph_de(cuenta).pedir(
                "GET", self._numero(bandeja), params={"fields": "display_phone_number,verified_name,quality_rating"}
            )
        except graph.TokenInvalido as error:
            tokens.marcar_invalido(cuenta, error)
            return canales.Salud(False, str(error))
        return canales.Salud(True, f"{datos.get('display_phone_number', '')} calidad {datos.get('quality_rating', '')}".strip())

    def plantillas(self, bandeja) -> list[dict]:
        return [plantillas.resumen(fila) for fila in plantillas.de_bandeja(bandeja).filter(estado=APROBADA)]
