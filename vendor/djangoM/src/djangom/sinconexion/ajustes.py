"""Los ajustes `SINCONEXION_*` leídos en un solo lugar, y lo que se arma con ellos (cascarón, versión, configuración)."""

import hashlib
from importlib.metadata import PackageNotFoundError
from importlib.metadata import version as version_de_paquete

from django.conf import settings
from django.contrib.staticfiles import finders
from django.contrib.staticfiles.storage import staticfiles_storage
from django.core.files.storage.handler import InvalidStorageError
from django.core.signals import setting_changed
from django.shortcuts import resolve_url
from django.templatetags.static import static
from django.urls import reverse
from django.utils.module_loading import import_string

from djangom.conf import ajuste

EXTENSIONES = (".css", ".js", ".woff2", ".svg", ".png", ".webp", ".ico")
# Formato de las cachés y de la base local: sube solo si cambia su estructura. El cascarón cambia con la versión.
FORMATO = "1"
CACHE_PAGINAS = f"dm-sc-paginas-{FORMATO}"
# Los subrecursos del mismo origen que referencian las páginas del día (JS, CSS e imágenes del CRM fuera del cascarón).
CACHE_ESTATICOS_DIA = f"dm-sc-estaticos-{FORMATO}"
ESTATICOS = ("djangom/",)


def nombre() -> str:
    return ajuste("SINCONEXION_NOMBRE", "CRM")


def iconos() -> list[dict]:
    propios = ajuste("SINCONEXION_ICONOS", None)
    if propios:
        return [{**i, "src": _url_de(i["src"])} for i in propios]
    return [
        {"src": static("djangom/sinconexion/icono-192.png"), "sizes": "192x192", "type": "image/png"},
        {"src": static("djangom/sinconexion/icono-512.png"), "sizes": "512x512", "type": "image/png"},
        {
            "src": static("djangom/sinconexion/icono-512.png"),
            "sizes": "512x512",
            "type": "image/png",
            "purpose": "maskable",
        },
    ]


def icono_ios() -> str:
    return _url_de(ajuste("SINCONEXION_ICONO_IOS", "djangom/sinconexion/icono-180.png"))


def _url_de(valor: str) -> str:
    """Una ruta absoluta o URL se queda; lo demás es un estático."""
    return valor if valor.startswith(("/", "http://", "https://")) else static(valor)


def alcance() -> str:
    return ajuste("SINCONEXION_ALCANCE", "/")


def manifiesto() -> dict:
    return {
        "name": nombre(),
        "short_name": ajuste("SINCONEXION_NOMBRE_CORTO", nombre()),
        "start_url": resolve_url(ajuste("SINCONEXION_START_URL", "/")),
        "scope": alcance(),
        "display": "standalone",
        "theme_color": color_tema(),
        "background_color": ajuste("SINCONEXION_COLOR_FONDO", "#ffffff"),
        "icons": iconos(),
        "lang": ajuste("SINCONEXION_IDIOMA", "es"),
    }


def color_tema() -> str:
    return ajuste("SINCONEXION_COLOR_TEMA", "#374151")


def paginas(usuario) -> list[str]:
    """Lo que `SINCONEXION_PAGINAS(usuario)` declara para el día, más la página de pendientes. Solo rutas del sitio."""
    funcion = ajuste("SINCONEXION_PAGINAS", None)
    if isinstance(funcion, str):
        funcion = import_string(funcion)
    urls = list(funcion(usuario) if funcion else [])
    urls.append(reverse("djangom_sinconexion:pendientes"))
    return [u for u in dict.fromkeys(str(u) for u in urls) if u.startswith("/") and not u.startswith("//")]


# cascaron() recorre el manifiesto o los finders: con DEBUG apagado los estáticos no cambian sin reiniciar, así que se
# calcula una vez por combinación de ajustes. Cambiar settings (pruebas) lo olvida.
_CASCARONES: dict[tuple, tuple[str, ...]] = {}


def _olvidar_cascarones(**kwargs):
    _CASCARONES.clear()


setting_changed.connect(_olvidar_cascarones, dispatch_uid="djangom_sinconexion_cascaron")


def cascaron() -> list[str]:
    """URLs de los estáticos que se precargan: los del manifiesto de staticfiles si el storage lo tiene (producción,
    con hash en el nombre) o los que encuentran los finders (desarrollo y pruebas), bajo SINCONEXION_ESTATICOS."""
    prefijos = tuple(ajuste("SINCONEXION_ESTATICOS", ESTATICOS))
    extra = tuple(ajuste("SINCONEXION_CASCARON_EXTRA", []))
    clave = (prefijos, extra, settings.STATIC_URL)
    if not settings.DEBUG and clave in _CASCARONES:
        return list(_CASCARONES[clave])
    try:
        manifiesto_hash = getattr(staticfiles_storage, "hashed_files", None)
    except InvalidStorageError:  # sin STORAGES["staticfiles"]: no hay manifiesto, mandan los finders
        manifiesto_hash = None
    if manifiesto_hash:
        nombres = list(manifiesto_hash)
    else:
        nombres = []
        for buscador in finders.get_finders():
            nombres += [ruta for ruta, _ in buscador.list(["CVS", ".*", "*~"])]
    elegidos = sorted({n.replace("\\", "/") for n in nombres})
    elegidos = [n for n in elegidos if n.startswith(prefijos) and n.endswith(EXTENSIONES)]
    lista = [static(n) for n in elegidos] + [_url_de(u) for u in extra]
    _CASCARONES[clave] = tuple(lista)
    return lista


def version(lista: list[str] | None = None) -> str:
    """SINCONEXION_VERSION, o una huella del paquete y del cascarón (`lista`, si ya se calculó): con estáticos nuevos
    (otro hash) cambia sola."""
    fija = ajuste("SINCONEXION_VERSION", None)
    if fija:
        return str(fija)
    try:
        paquete = version_de_paquete("djangom")
    except PackageNotFoundError:
        paquete = "0"
    lista = cascaron() if lista is None else lista
    return hashlib.sha256((paquete + "\n" + "\n".join(lista)).encode()).hexdigest()[:12]


def cache_cascaron(ver: str | None = None) -> str:
    return f"dm-sc-cascaron-{FORMATO}-{ver or version()}"


def push() -> str:
    """URL del script de Web Push que el service worker importa (`SINCONEXION_PUSH`): True es el de djangom.bandeja."""
    valor = ajuste("SINCONEXION_PUSH", False)
    if valor is True:
        return static("djangom/bandeja/sw.js")
    return _url_de(valor) if valor else ""


def configuracion_pagina() -> dict:
    """Lo que lee sinconexion.js (va en un <script type=application/json> que pone `{% sinconexion_cabecera %}`)."""
    return {
        "sw": reverse("djangom_sinconexion:service_worker"),
        "alcance": alcance(),
        "dia": reverse("djangom_sinconexion:dia"),
        "pendientes": reverse("djangom_sinconexion:pendientes"),
        "login": resolve_url(settings.LOGIN_URL),
        "cachePaginas": CACHE_PAGINAS,
        "cacheEstaticos": CACHE_ESTATICOS_DIA,
        "csrfGalleta": settings.CSRF_COOKIE_NAME,
        "colaMax": ajuste("SINCONEXION_COLA_MAX", 200),
        "colaMb": ajuste("SINCONEXION_COLA_MB", 300),
    }


def configuracion_sw() -> dict:
    lista = cascaron()
    ver = version(lista)
    return {
        "version": ver,
        "cascaron": cache_cascaron(ver),
        "paginas": CACHE_PAGINAS,
        "estaticosDia": CACHE_ESTATICOS_DIA,
        "precarga": lista + [reverse("djangom_sinconexion:sin_senal")],
        "sinSenal": reverse("djangom_sinconexion:sin_senal"),
        "estaticos": settings.STATIC_URL if settings.STATIC_URL.startswith("/") else "",
        "cola": static("djangom/sinconexion/cola.js"),
        "push": push(),
        "login": resolve_url(settings.LOGIN_URL),
        "csrfGalleta": settings.CSRF_COOKIE_NAME,
    }
