"""Archivos subidos (MEDIA_ROOT) servidos por Django con sesión, en local y en producción.

En producción nadie más sirve /media/: Caddy solo atiende /static/. Las firmas de clientes y proveedores no pueden ser
públicas por URL, así que todo pasa por aquí. Cada carpeta declara quién la lee, según la pantalla que la pinta: lo que
no tiene regla solo lo lee el administrador (por ejemplo, las hojas en curso de djangom.importar).
`serve` ya rechaza rutas fuera de MEDIA_ROOT.
"""

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.http import Http404
from django.views.static import serve
from djangom import permisos
from djangom.adjuntos.models import Adjunto

from comercial.vistas_cotizaciones import visibles as cotizaciones_visibles
from operacion.models import Remision

from .adjuntos import puede_ver_archivo
from .alcance import remisiones_visibles

# «base-instalada/» (fotos de placa y equipo en la planta del cliente) no va: es solo para el personal interno.
PUBLICAS_DEL_PORTAL = ("razones/", "productos/", "paquetes/")


def _adjunto(usuario, ruta: str) -> bool:
    adjunto = Adjunto.objects.select_related("content_type").filter(archivo=ruta).first()
    return adjunto is not None and puede_ver_archivo(usuario, adjunto)


def _firma_de_remision(usuario, ruta: str) -> bool:
    # El nombre es predecible (remision-<pk>.png): con «P», el módulo no basta.
    return permisos.puede(usuario, "remisiones.ver") and remisiones_visibles(
        usuario, Remision.objects.filter(firma=ruta)
    ).exists()


def _foto_de_partida(usuario, ruta: str) -> bool:
    return permisos.puede(usuario, "cotizaciones.ver") and cotizaciones_visibles(usuario).filter(
        venta__partidas__coebsa__imagen=ruta
    ).exists()


def _foto_de_componente(usuario, ruta: str) -> bool:
    return permisos.puede(usuario, "cotizaciones.ver") and cotizaciones_visibles(usuario).filter(
        venta__partidas__componentes__imagen=ruta
    ).exists()


REGLAS = {
    "adjuntos/": _adjunto,
    "firmas/remisiones/": _firma_de_remision,
    "partidas/": _foto_de_partida,
    "componentes/": _foto_de_componente,
    "firmas/equipos/": lambda usuario, ruta: permisos.puede(usuario, "equipos.ver"),
    "base-instalada/": lambda usuario, ruta: permisos.puede(usuario, "clientes.ver"),
    "no-inventariado/": lambda usuario, ruta: permisos.puede(usuario, "inventario.ver"),
}


def _puede_leer(usuario, ruta: str) -> bool:
    if ruta.startswith(PUBLICAS_DEL_PORTAL) or permisos.es_admin(usuario):
        return True
    return any(ruta.startswith(prefijo) and regla(usuario, ruta) for prefijo, regla in REGLAS.items())


@login_required
def media(request, ruta: str):
    # La ruta se normaliza ANTES de comparar el prefijo: con «razones/../firmas/…» el prefijo pasaba y `serve` solo
    # acota a MEDIA_ROOT, así que un usuario del portal leía firmas (consejo, 2026-11-03).
    partes = ruta.replace("\\", "/").split("/")
    if any(p in ("", ".", "..") for p in partes):
        raise Http404
    if not _puede_leer(request.user, ruta):
        raise Http404
    respuesta = serve(request, ruta, document_root=settings.MEDIA_ROOT)
    respuesta["Cache-Control"] = "private, max-age=3600"
    return respuesta
