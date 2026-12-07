"""El canal: lo que la bandeja le pide a Messenger. El núcleo no sabe de 24 horas ni de hilos ajenos: los lee de `capacidades`
y de `ventana`."""

import json
import logging

from django.core.exceptions import ValidationError

from djangom.adjuntos import servicios as adjuntos
from djangom.bandeja import canales
from djangom.bandeja.models import TipoMensaje
from djangom.conf import ajuste
from djangom.meta import graph, tokens
from djangom.meta.webhook import CABECERA_FIRMA, firma_valida

from . import agente_humano, hilos, normalizar, plantillas

log = logging.getLogger(__name__)

MB = 1024 * 1024
TIPOS_MEDIO = {TipoMensaje.IMAGEN: "image", TipoMensaje.VIDEO: "video", TipoMensaje.AUDIO: "audio",
               TipoMensaje.DOCUMENTO: "file"}  # fmt: skip
HILO_DE_META_AI = (10, 2018300)


class EnvioInvalido(Exception):
    """El mensaje no se puede mandar así, por más veces que se intente."""


def _es_con_etiqueta(mensaje) -> bool:
    return "etiqueta" in (mensaje.plantilla or {})


class CanalMessenger(canales.Canal):
    slug = plantillas.SLUG
    nombre = "Messenger"
    capacidades = canales.Capacidades(
        tipos={TipoMensaje.TEXTO: 2000, TipoMensaje.IMAGEN: 8 * MB, TipoMensaje.VIDEO: 25 * MB, TipoMensaje.AUDIO: 25 * MB,
               TipoMensaje.DOCUMENTO: 25 * MB},
        adjuntos_por_mensaje=1, plantillas=True, ventana_horas=24, iniciar_conversacion=False, acuses_entrega=True,
        acuses_lectura=True, responder_a=True,
    )  # fmt: skip

    def verificar_webhook(self, request, bandeja) -> bool:
        return firma_valida(request.body, request.headers.get(CABECERA_FIRMA))

    def normalizar(self, payload, bandeja) -> list:
        return normalizar.normalizar(payload, bandeja)

    def ventana(self, conversacion) -> canales.Ventana:
        """Con el hilo en manos de otra app no se escribe: una plantilla tampoco lo arreglaría."""
        ventana = super().ventana(conversacion)
        if hilos.ajeno(conversacion):
            return canales.Ventana(abierta=False, cierra_en=ventana.cierra_en, requiere_plantilla=False)
        return ventana

    def _pagina(self, bandeja) -> str:
        pagina = plantillas.pagina_de(bandeja)
        if not pagina:
            raise EnvioInvalido("La bandeja no tiene `page_id`.")
        return pagina

    def _tipo_de_envio(self, mensaje) -> dict:
        """Cómo va este mensaje según la ventana de ahora, no la de cuando entró a la cola."""
        conversacion = mensaje.conversacion
        if hilos.ajeno(conversacion):
            raise EnvioInvalido("Otra app tiene este hilo.")
        abierta = self.ventana(conversacion).abierta
        if _es_con_etiqueta(mensaje):
            if mensaje.plantilla.get("etiqueta") != agente_humano.ETIQUETA:
                raise EnvioInvalido(f"Etiqueta no admitida: {mensaje.plantilla.get('etiqueta')}.")
            if mensaje.por_bot or mensaje.enviado_por_id is None:
                raise EnvioInvalido("HUMAN_AGENT es solo para una persona que responde a mano, no para un bot.")
            if not abierta:
                if motivo := agente_humano.por_que_no(conversacion):
                    raise EnvioInvalido(motivo)
                return {"messaging_type": "MESSAGE_TAG", "tag": agente_humano.ETIQUETA}
        elif not abierta:
            raise EnvioInvalido("La ventana de respuesta se cerró antes de que saliera el mensaje.")
        return {"messaging_type": "RESPONSE"}

    def _plantilla(self, mensaje) -> dict:
        datos = mensaje.plantilla or {}
        try:
            fila = plantillas.elegir(mensaje.bandeja, datos.get("nombre") or "", datos.get("idioma") or "")
            plantilla, _ = plantillas.armar(fila, datos.get("variables"))
        except ValidationError as error:
            raise EnvioInvalido("; ".join(error.messages)) from error
        return {"template": plantilla}

    def _armar(self, mensaje) -> dict:
        """Los argumentos de `Graph.pedir`. `metadata` lleva `clave_envio`, que vuelve en el eco."""
        comun = {"recipient": {"id": mensaje.conversacion.identidad.id_externo}}
        if mensaje.id_respuesta_a:
            comun["reply_to"] = {"mid": mensaje.id_respuesta_a}
        clave = str(mensaje.clave_envio)
        if mensaje.plantilla is not None and not _es_con_etiqueta(mensaje):
            if hilos.ajeno(mensaje.conversacion):
                raise EnvioInvalido("Otra app tiene este hilo.")
            return {"json": {**comun, "message": self._plantilla(mensaje)}}
        comun |= self._tipo_de_envio(mensaje)
        if mensaje.tipo not in TIPOS_MEDIO:
            return {"json": {**comun, "message": {"text": mensaje.cuerpo, "metadata": clave}}}
        archivo = adjuntos.adjuntos_de(mensaje).first()
        if archivo is None:
            raise EnvioInvalido("El mensaje no tiene su archivo.")
        if mensaje.cuerpo:
            raise EnvioInvalido("Messenger no admite texto junto a un archivo: mándalo en otro mensaje.")
        with archivo.archivo.open("rb") as abierto:
            contenido = abierto.read()
        medio = {"attachment": {"type": TIPOS_MEDIO[mensaje.tipo], "payload": {"is_reusable": False}}, "metadata": clave}
        campos = {k: json.dumps(v) if isinstance(v, dict) else v for k, v in {**comun, "message": medio}.items()}
        return {"data": campos, "files": {"filedata": (archivo.nombre, contenido, archivo.mime)}}

    def enviar(self, mensaje) -> canales.ResultadoEnvio:
        """Sin reintentos a ciegas: lo que pudo haber entrado (un 5xx, un corte) espera CANAL_MESSENGER_ESPERA_AMBIGUA, para que
        el eco con `clave_envio` llegue antes y evite el duplicado.

        shortcut: una plantilla no lleva `metadata`, porque las páginas leídas no dicen que se pueda; tras una falla ambigua
        podría salir dos veces. Mejorar en cuanto se pruebe contra Meta."""
        ambigua = int(ajuste("CANAL_MESSENGER_ESPERA_AMBIGUA", 120))
        cuenta = None
        try:
            cuenta = tokens.cuenta_de(mensaje.bandeja.credencial)
            pagina = self._pagina(mensaje.bandeja)
            argumentos = self._armar(mensaje)
            respuesta = tokens.graph_de(cuenta).pedir("POST", f"{pagina}/messages", idempotente=False, **argumentos)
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
            if (error.codigo, error.subcodigo) == HILO_DE_META_AI:
                hilos.marcar(mensaje.conversacion, es_ajeno=True)
            return canales.ResultadoEnvio.definitivo(str(error))
        id_externo = respuesta.get("message_id") if isinstance(respuesta, dict) else None
        if not id_externo:
            return canales.ResultadoEnvio.reintentar("Meta aceptó sin dar id de mensaje.", espera_segundos=ambigua)
        return canales.ResultadoEnvio.enviado(str(id_externo))

    def descargar_adjunto(self, adjunto) -> bytes:
        """Sin token: el enlace del webhook ya viene firmado, y `bajar` solo acepta hosts de Meta. No hay cómo pedir otro: uno
        caducado falla hasta que la bandeja lo da por perdido, y el mensaje queda con su motivo."""
        if not adjunto.url_externa:
            raise graph.MedioCaducado("El medio no trae enlace.")
        tope = int(ajuste("CANAL_MESSENGER_MEDIO_MAX_MB", 25)) * MB
        contenido, tipo = graph.Graph().bajar(adjunto.url_externa, tope_bytes=tope)
        if not adjunto.mime:
            # El webhook no trae el tipo, y `bandeja` arma el nombre con él después de esta llamada.
            adjunto.mime = tipo.split(";")[0].strip()[:100]
        return contenido

    def ping(self, bandeja) -> canales.Salud:
        cuenta = tokens.cuenta_de(bandeja.credencial)
        pagina = plantillas.pagina_de(bandeja)
        try:
            datos = tokens.graph_de(cuenta).pedir("GET", pagina, params={"fields": "id,name"})
        except graph.TokenInvalido as error:
            tokens.marcar_invalido(cuenta, error)
            return canales.Salud(False, str(error))
        if str(datos.get("id")) != pagina:
            return canales.Salud(False, "El token es de otra Página.")
        return canales.Salud(True, str(datos.get("name") or ""))

    def plantillas(self, bandeja) -> list[dict]:
        return [plantillas.resumen(f) for f in plantillas.enviables(bandeja)]
