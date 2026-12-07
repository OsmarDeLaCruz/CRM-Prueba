"""Fuentes de la búsqueda global: cada una es una función `(request, q) -> iterable de Resultado` que el proyecto
registra al arrancar (en el `ready()` de su app)."""

import itertools
import logging
from collections.abc import Callable
from dataclasses import dataclass

from django.utils.http import url_has_allowed_host_and_scheme

from djangom.conf import ajuste

log = logging.getLogger("djangom.paleta")


@dataclass(frozen=True)
class Resultado:
    """Una fila de la paleta. `url` local o del mismo host (otra se descarta). `icono`: nombre de djangom.iconos que
    use alguna fuente registrada (son los que `{% paleta %}` lleva a la página); si falta, el de la fuente."""

    titulo: str
    url: str
    detalle: str | None = None
    icono: str | None = None


@dataclass(frozen=True)
class Fuente:
    clave: str
    titulo: str
    funcion: Callable
    icono: str | None
    orden: int
    permiso: str | None


_FUENTES: dict[str, Fuente] = {}


def registrar_fuente(
    clave: str,
    titulo: str,
    funcion: Callable | None = None,
    *,
    icono: str | None = None,
    orden: int = 100,
    permiso: str | None = None,
):
    """Agrega (o reemplaza) la fuente `clave`. Sin `funcion`, sirve de decorador.

    `permiso` («fianzas.ver») oculta la fuente a quien no lo tenga, con `djangom.permisos.puede`; el alcance por fila
    sigue siendo de la función, que recibe el `request` para filtrar con `permisos.visibles(request.user, qs)`.
    """
    if funcion is None:
        return lambda f: registrar_fuente(clave, titulo, f, icono=icono, orden=orden, permiso=permiso) or f
    _FUENTES[clave] = Fuente(clave, titulo, funcion, icono, orden, permiso)
    return None


def quitar_fuente(clave: str) -> None:
    _FUENTES.pop(clave, None)


def fuentes() -> list[Fuente]:
    """Las fuentes en el orden en que se muestran: `orden` y, a igual orden, el de registro."""
    return sorted(_FUENTES.values(), key=lambda f: f.orden)


def limite() -> int:
    """Cuántos resultados toma de cada fuente (`DJANGOM["PALETA_MAX_POR_FUENTE"]`, 5). La fuente puede cortar su
    consulta con esto para no traer filas de más."""
    return ajuste("PALETA_MAX_POR_FUENTE", 5)


def minimo() -> int:
    """Caracteres a partir de los que se pregunta al servidor (`DJANGOM["PALETA_MIN_CARACTERES"]`, 2)."""
    return ajuste("PALETA_MIN_CARACTERES", 2)


def _visible(fuente: Fuente, usuario) -> bool:
    if not fuente.permiso:
        return True
    from djangom.permisos import puede

    return puede(usuario, fuente.permiso)


def _resultado(crudo, request, fuente: Fuente) -> dict | None:
    if isinstance(crudo, dict):
        crudo = Resultado(**crudo)
    url = str(crudo.url or "")
    # Frontera de confianza: un título o una URL salen de datos capturados; un «javascript:» o un host ajeno no viajan.
    if not url or not url_has_allowed_host_and_scheme(url, {request.get_host()}, request.is_secure()):
        log.warning("paleta: la fuente %s devolvió una URL no permitida: %r", fuente.clave, url)
        return None
    return {
        "titulo": str(crudo.titulo),
        "url": url,
        "detalle": str(crudo.detalle) if crudo.detalle else "",
        "icono": crudo.icono or fuente.icono or "",
    }


def buscar(request, q: str) -> list[dict]:
    """Los grupos con resultados para `q`, ya cortados a `limite()`. Una fuente que lanza una excepción se registra en
    el log y se salta: las demás responden igual."""
    grupos = []
    for fuente in fuentes():
        try:
            if not _visible(fuente, request.user):
                continue
            filas = [
                _resultado(r, request, fuente) for r in itertools.islice(fuente.funcion(request, q) or (), limite())
            ]
        except Exception:
            log.exception("paleta: falló la fuente %s", fuente.clave)
            continue
        filas = [f for f in filas if f]
        if filas:
            grupos.append(
                {"clave": fuente.clave, "titulo": fuente.titulo, "icono": fuente.icono or "", "resultados": filas}
            )
    return grupos


__all__ = ["Fuente", "Resultado", "buscar", "fuentes", "limite", "minimo", "quitar_fuente", "registrar_fuente"]
