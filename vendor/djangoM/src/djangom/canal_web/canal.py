"""El canal para `bandeja`: entregar a un visitante es dejar el mensaje donde su widget lo lee."""

from djangom.bandeja import canales
from djangom.bandeja.models import Bandeja

from .seguridad import origenes_de

SLUG = "web"
MAX_CARACTERES = 4000


class CanalWeb(canales.Canal):
    slug = SLUG
    nombre = "Widget web"
    # `iniciar_conversacion` no: al visitante solo se llega cuando él abrió el widget.
    capacidades = canales.Capacidades(tipos={"texto": MAX_CARACTERES, "imagen": None, "documento": None})

    def verificar_webhook(self, request, bandeja: Bandeja) -> bool:
        """Nada entra por el webhook genérico: `bandeja.clave` es pública en este canal, va en el sitio."""
        return False

    def normalizar(self, payload, bandeja) -> list:
        return []

    def enviar(self, mensaje) -> canales.ResultadoEnvio:
        return canales.ResultadoEnvio.enviado()

    def descargar_adjunto(self, adjunto) -> bytes:
        """Ninguna fila de este canal queda por descargar: nunca se pide una URL que venga de afuera."""
        raise ValueError("El canal web no descarga archivos.")

    def ping(self, bandeja: Bandeja) -> canales.Salud:
        origenes = origenes_de(bandeja)
        if not origenes:
            return canales.Salud(False, "Sin orígenes permitidos: el widget rechaza toda petición.")
        return canales.Salud(True, f"{len(origenes)} orígenes permitidos.")
