"""Menú lateral de todo CRM (riel de íconos en escritorio, cajón en el teléfono): las entradas y la marca que pinta
`djangom/ui/_riel.html`. Sacado de fina (`fianzas/menu.py`) y Versa.

    from djangom.ui.menu import Entrada, Marca, Seccion, marcar_activa

    def menu(request):  # context processor del proyecto
        if not request.user.is_authenticated:
            return {}
        entradas = [
            Entrada("Inicio", reverse("inicio"), "home", atajo="i"),
            Entrada("Clientes", reverse("clientes:lista"), "building"),
        ]
        entradas = [e for e in entradas if puede_ver(request.user, e)]  # los permisos los decide el proyecto
        return {"menu": marcar_activa(entradas, request.path), "marca": Marca("AC", "Acme", "y Asociados")}

Con muchas entradas, `Seccion(titulo, entradas)` las agrupa (va en la misma lista, junto a entradas sueltas) y lo
que va abajo del riel, fuera del desplazamiento (Configuración), se pasa aparte como `pie`:

        menu = [Entrada("Inicio", ...), Seccion("Comercial", [Entrada("Clientes", ...), ...]), ...]
        return {"menu": marcar_activa(menu, request.path), "pie": marcar_activa(pie, request.path), ...}

Aquí no hay dominio ni permisos: el proyecto arma la lista con lo que el usuario puede ver y este módulo solo marca
cuál es la sección actual.
"""

from dataclasses import dataclass, replace
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Entrada:
    """Una sección del menú. `icono` es un nombre de djangom.iconos; `atajo` es una letra (p. ej. "c": «g» y luego «c») que anuncia el riel y lo
    atiende la paleta de comandos, que lee `data-dm-atajo`."""

    nombre: str
    href: str
    icono: str
    activa: bool = False
    atajo: str | None = None


@dataclass(frozen=True)
class Marca:
    """La marca en la cabeza del riel: `monograma` (2 o 3 letras) se ve con el riel cerrado; `nombre` y `detalle`
    (segunda línea, opcional) al abrirlo y en la barra del teléfono."""

    monograma: str
    nombre: str
    detalle: str | None = None
    href: str = "/"
    imagen: str | None = None
    """URL de un logo que sustituye al monograma (mismo tamaño con el riel cerrado); su alt es `nombre`."""


@dataclass(frozen=True)
class Seccion:
    """Un grupo de entradas con título. Con el riel cerrado se ve como un separador fino; abierto, con su rótulo."""

    titulo: str
    entradas: list[Entrada] | tuple[Entrada, ...]
    es_seccion = True  # la plantilla la distingue de una Entrada sin isinstance


def _ruta(href: str) -> str:
    return urlsplit(href).path or "/"


def _contiene(base: str, ruta: str) -> bool:
    """`ruta` está dentro de la sección `base`: la misma ruta o una por debajo, sin confundir /cliente con /clientes."""
    if base == "/":
        return ruta == "/"
    return ruta == base or ruta.startswith(base.rstrip("/") + "/")


def _planas(entradas):
    for elemento in entradas:
        if isinstance(elemento, Seccion):
            yield from elemento.entradas
        else:
            yield elemento


def marcar_activa(entradas: list[Entrada | Seccion], ruta: str) -> list[Entrada | Seccion]:
    """Copia de `entradas` con la sección de `ruta` marcada como activa y las demás no.

        Gana la más específica (la de ruta más larga): en fina «Documentos por revisar» (/portal/revisiones/) cuelga de
        «Cuentas del portal» (/portal/) y solo una debe quedar marcada. La de inicio ("/") solo es activa en "/". El query
        string del href no cuenta. Sin coincidencia, ninguna queda activa. Las secciones se recorren por dentro y se
    devuelven con la misma forma; el pie se marca con su propia llamada."""
    candidatas = [e for e in _planas(entradas) if _contiene(_ruta(e.href), ruta)]
    mejor = max(candidatas, key=lambda e: len(_ruta(e.href)), default=None)

    def marcar(elemento):
        if isinstance(elemento, Seccion):
            return replace(elemento, entradas=[marcar(e) for e in elemento.entradas])
        return replace(elemento, activa=elemento is mejor)

    return [marcar(e) for e in entradas]
