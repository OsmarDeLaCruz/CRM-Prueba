"""Servir un adjunto: por Django con FileResponse, o con una URL firmada de corta duración si el storage la da (S3).

Quién puede verlo lo decide la vista (vistas.descargar: permiso del módulo y `permisos.exigir` sobre el objeto
dueño); aquí solo se arma la respuesta. django-storages no es dependencia: se reconoce un storage que firma URLs
porque tiene `querystring_auth` encendido y su `url()` acepta `expire` (S3Storage). En ese caso el archivo no pasa
por Django (no ocupa un worker mientras baja) y el enlace muere en DJANGOM["ADJUNTOS_URL_FIRMADA_SEG"] segundos.

Con un storage local, MEDIA_URL no debe servirse en público: el único camino al archivo es esta respuesta.
"""

import inspect

from django.http import FileResponse, Http404, HttpResponseRedirect
from django.utils.http import content_disposition_header

from djangom.conf import ajuste

from .models import Adjunto


def _privada(respuesta):
    respuesta["Cache-Control"] = "private, no-store"
    respuesta["X-Content-Type-Options"] = "nosniff"
    respuesta["Referrer-Policy"] = "no-referrer"
    return respuesta


def url_firmada(adjunto: Adjunto, en_linea: bool) -> str | None:
    """URL firmada del storage, o None si el storage no firma (local, o S3 con querystring_auth apagado)."""
    storage = adjunto.archivo.storage
    if not getattr(storage, "querystring_auth", False):
        return None
    try:
        parametros = inspect.signature(storage.url).parameters
    except (TypeError, ValueError):
        return None
    if "expire" not in parametros:
        return None
    opciones = {"expire": int(ajuste("ADJUNTOS_URL_FIRMADA_SEG", 120))}
    if "parameters" in parametros:
        # S3 responde con el nombre original y el tipo detectado, no con los del objeto en el bucket.
        opciones["parameters"] = {
            "ResponseContentDisposition": content_disposition_header(not en_linea, adjunto.nombre),
            "ResponseContentType": adjunto.mime,
        }
    return storage.url(adjunto.archivo.name, **opciones)


def servir(adjunto: Adjunto, descargar: bool = False):
    """La respuesta con el archivo. PDF e imágenes se abren en el navegador salvo con `descargar`; lo demás siempre
    se descarga. El nombre con acentos va en `filename*` (RFC 5987) y con `nosniff` el navegador respeta el tipo
    detectado. Sin el archivo físico: 404 (cimejal)."""
    en_linea = adjunto.en_linea and not descargar
    url = url_firmada(adjunto, en_linea)
    if url:
        return _privada(HttpResponseRedirect(url))
    if not adjunto.archivo or not adjunto.archivo.storage.exists(adjunto.archivo.name):
        raise Http404("El archivo ya no está en el servidor.")
    respuesta = FileResponse(
        adjunto.archivo.open("rb"), as_attachment=not en_linea, filename=adjunto.nombre, content_type=adjunto.mime
    )
    return _privada(respuesta)
