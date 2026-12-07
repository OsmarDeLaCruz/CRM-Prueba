"""/media/ servido por Django con sesión y una regla de permiso por carpeta, y archivos sueltos servidos por vista.

Sacado de coebsa (01e8e2f, nucleo/media.py: cada carpeta declara quién la lee, lo demás solo el administrador) y de
hatch-crm (e42b936: el logo de un cliente por una vista con permiso, porque en el VPS nadie sirve MEDIA_URL).
En producción el servidor web publica solo /static/; todo archivo subido pasa por aquí o por una vista propia.

    from djangom import permisos
    from djangom.adjuntos.media import regla_adjuntos, servir_archivo, servir_media

    urlpatterns = [
        path("media/<path:ruta>", servir_media({
            "adjuntos/": regla_adjuntos,                                           # o la carpeta de ADJUNTOS_CARPETA
            "logos/": lambda usuario, ruta: permisos.puede(usuario, "clientes.ver"),
            "productos/": lambda usuario, ruta: True,                              # cualquiera con sesión
        }), name="media"),
    ]

    @requiere("clientes.ver")
    def logo(request, pk):                                 # mejor que una regla cuando el archivo es de un registro
        cliente = permisos.obtener(request.user, Contacto, pk=pk)
        return servir_archivo(cliente.ficha.logo)

Reglas: `callable(usuario, ruta) -> bool`. Cada prefijo termina en «/» y decide solo el más largo que empate, para que
una carpeta abierta no abra una subcarpeta con regla propia. Sin regla, solo el administrador (`permisos.es_admin`);
lo que no se puede leer responde 404, igual que lo que no existe, para no confirmar que existe. Sin sesión, al login.
Una ruta con «..», «.», segmentos vacíos, barra invertida o byte nulo es 404 antes de mirar el prefijo: Django ya
decodificó el %2e%2e de la URL, y `serve` solo acota a MEDIA_ROOT, no al prefijo (coebsa: con «razones/../firmas/…» el
prefijo pasaba). Se lee del storage por defecto (o el que se pase), no del disco: sirve igual con S3.

La respuesta lleva `Cache-Control: private` (nunca en un caché compartido), `nosniff` y `CSP: sandbox`: un SVG o un
HTML subido no ejecuta script en el origen del CRM aunque se abra directo.
"""

import mimetypes

from django.contrib.auth.decorators import login_required
from django.core.files.storage import default_storage
from django.http import FileResponse, Http404

from djangom import permisos

MAX_AGE = 3600


def ruta_segura(ruta: str) -> bool:
    """Relativa, sin «..», «.», segmentos vacíos, barra invertida ni byte nulo."""
    if not ruta or "\x00" in ruta or "\\" in ruta:
        return False
    return all(parte not in ("", ".", "..") for parte in ruta.split("/"))


def _privada(respuesta, max_age: int):
    respuesta["Cache-Control"] = f"private, max-age={int(max_age)}"
    respuesta["X-Content-Type-Options"] = "nosniff"
    respuesta["Content-Security-Policy"] = "sandbox"
    return respuesta


def _responder(archivo, nombre: str, max_age: int):
    tipo = mimetypes.guess_type(nombre)[0] or "application/octet-stream"
    return _privada(FileResponse(archivo, content_type=tipo), max_age)


def servir_archivo(archivo, max_age: int = MAX_AGE):
    """Un FileField (`ficha.logo`) como respuesta privada; 404 si está vacío o el archivo ya no está. Quién lo ve lo
    decide la vista que lo llama (hatch-crm e42b936: el logo de un cliente, a quien ve al cliente)."""
    if not archivo or not archivo.storage.exists(archivo.name):
        raise Http404("Archivo no encontrado")
    return _responder(archivo.open("rb"), archivo.name, max_age)


def regla_adjuntos(usuario, ruta: str) -> bool:
    """Un archivo de djangom.adjuntos: lo lee quien lo descargaría por la vista (módulo de adjuntos para ver, el
    módulo del dueño y el dueño visible)."""
    from . import servicios
    from .models import Adjunto
    from .servicios import modelo_permitido, modulo

    adjunto = Adjunto.objects.select_related("content_type").filter(archivo=ruta).first()
    if adjunto is None or not permisos.puede(usuario, f"{modulo()}.ver"):
        return False
    modelo = modelo_permitido(adjunto.content_type)
    if modelo is None or not servicios.llega_al_dueno(usuario, modelo, "ver"):
        return False
    dueno = adjunto.objeto
    return dueno is not None and permisos.visibles(usuario, modelo._default_manager.filter(pk=dueno.pk)).exists()


def servir_media(reglas: dict, storage=None, max_age: int = MAX_AGE):
    """La vista de `path("media/<path:ruta>", ...)`. `reglas`: {prefijo: callable(usuario, ruta) -> bool}."""
    for prefijo in reglas:
        if not prefijo.endswith("/") or not ruta_segura(prefijo.rstrip("/")):
            raise ValueError(f"Prefijo de media inválido: {prefijo!r} (relativo y terminado en «/»).")
    por_largo = sorted(reglas.items(), key=lambda par: len(par[0]), reverse=True)

    def puede_leer(usuario, ruta: str) -> bool:
        if permisos.es_admin(usuario):
            return True
        regla = next((r for prefijo, r in por_largo if ruta.startswith(prefijo)), None)
        return regla is not None and bool(regla(usuario, ruta))

    @login_required
    def media(request, ruta: str):
        if not ruta_segura(ruta) or not puede_leer(request.user, ruta):
            raise Http404("Archivo no encontrado")
        almacen = storage or default_storage
        if not almacen.exists(ruta):
            raise Http404("Archivo no encontrado")
        return _responder(almacen.open(ruta, "rb"), ruta, max_age)

    return media
