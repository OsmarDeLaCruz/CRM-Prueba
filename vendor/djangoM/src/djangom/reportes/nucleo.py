"""La declaración de un reporte y su registro. Nada aquí consulta la base: se importa antes de que las apps estén listas."""

import re

from django.core.exceptions import ImproperlyConfigured

from djangom import permisos
from djangom.periodo import CLAVES_PERIODO
from djangom.periodo._base import NO_VIAJAN
from djangom.permisos._registro import NIVELES_CON_PERMISO

MODULO = "reportes"
VER = f"{MODULO}.ver"
CLAVE = re.compile(r"[a-z0-9][a-z0-9_-]{0,59}")
# Un filtro con uno de estos nombres chocaría con la barra de periodo, la paginación o la descarga en la misma URL.
RESERVADOS = frozenset(CLAVES_PERIODO) | NO_VIAJAN | {"pagina"}


class ReporteDesconocido(LookupError):
    pass


class Reporte:
    """Se hereda, se llena y se registra con `@registrar`. Ver el ejemplo en el paquete.

    `periodo`: el que aplica si no se pide otro (un atajo o modo de `djangom.periodo`); None, reporte sin periodo.
    `comparar`: arma `ctx.anterior` y `ctx.comparable` (días cerrados contra el mismo tramo anterior).
    `contaminado`: las filas traen texto de terceros; las acciones marcan el contexto del agente.
    """

    clave: str = ""
    titulo: str = ""
    descripcion: str = ""
    modulo: str = MODULO
    permiso: str = ""
    periodo: str | None = "este_mes"
    comparar: bool = False
    contaminado: bool = False
    filtros: dict = {}  # noqa: RUF012 - se declara en la subclase y nunca se muta: el formulario copia cada campo
    columnas: tuple = ()

    def filas(self, ctx):
        """Las filas para `ctx`: queryset (se pagina y se exporta sin cargarlo entero), lista o generador; cada fila,
        dict, secuencia u objeto."""
        raise NotImplementedError

    def campos(self, usuario) -> dict:
        """Los filtros para este usuario; se sobrescribe si las opciones dependen de lo que puede ver."""
        return self.filtros

    def columnas_para(self, ctx):
        """Se sobrescribe si un filtro cambia las columnas (agrupar por producto o por marca)."""
        return self.columnas

    def indicadores(self, ctx) -> list:
        return []

    def grafica(self, ctx):
        return None

    @property
    def permiso_requerido(self) -> str:
        return self.permiso or f"{self.modulo}.ver"

    def puede(self, usuario) -> bool:
        return permisos.puede(usuario, VER) and permisos.puede(usuario, self.permiso_requerido)


_reportes: dict[str, Reporte] = {}


def _revisar(reporte: Reporte) -> None:
    nombre = type(reporte).__name__
    if not CLAVE.fullmatch(reporte.clave or ""):
        raise ImproperlyConfigured(f"{nombre}: clave inválida {reporte.clave!r} (minúsculas, dígitos, «-» y «_»).")
    if not reporte.titulo or not reporte.columnas:
        raise ImproperlyConfigured(f"{reporte.clave}: un reporte necesita `titulo` y `columnas`.")
    _, punto, nivel = reporte.permiso_requerido.partition(".")
    if not punto or nivel not in NIVELES_CON_PERMISO:
        raise ImproperlyConfigured(f"{reporte.clave}: permiso inválido {reporte.permiso_requerido!r} (modulo.nivel).")
    chocan = RESERVADOS & set(reporte.filtros)
    if chocan:
        raise ImproperlyConfigured(f"{reporte.clave}: filtros con nombre reservado: {sorted(chocan)}.")
    if reporte.comparar and reporte.periodo is None:
        raise ImproperlyConfigured(f"{reporte.clave}: `comparar` necesita periodo.")


def registrar(clase: type[Reporte]) -> type[Reporte]:
    """Decorador o función. La misma clase otra vez no hace nada; otra clase con la misma clave es un error."""
    reporte = clase()
    _revisar(reporte)
    previo = _reportes.get(reporte.clave)
    if previo is not None and type(previo) is not clase:
        raise ImproperlyConfigured(f"Reporte repetido: {reporte.clave!r} ({type(previo).__name__} y {clase.__name__}).")
    if previo is None:
        _reportes[reporte.clave] = reporte
    return clase


def quitar(clave: str) -> None:
    _reportes.pop(clave, None)


def obtener(clave: str) -> Reporte:
    try:
        return _reportes[clave]
    except KeyError:
        raise ReporteDesconocido(f"No existe el reporte {clave!r}.") from None


def todos() -> list[Reporte]:
    return list(_reportes.values())


def visibles(usuario) -> list[Reporte]:
    """El catálogo de un usuario, en orden de registro."""
    return [r for r in _reportes.values() if r.puede(usuario)]
