"""Listas con vistas: el proyecto declara cada una con sus predefinidas, el permiso para verla y su contador.

La consulta de una vista es el querystring normalizado: sin página, sin valores vacíos, claves y valores en orden, y
del selector de periodo solo lo que usa su modo (el formulario de djangom.periodo envía mes, t, desde y hasta aunque el
modo sea «mes»). Así el mismo filtro, llegue de un enlace o del formulario, da la misma consulta.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from urllib.parse import urlencode

from django.core.exceptions import ImproperlyConfigured
from django.http import QueryDict

from djangom.periodo import CLAVES_PERIODO
from djangom.ui.pestanas import PARAMETROS_DE_PAGINA

# Lo que usa cada modo del selector de periodo; un atajo («este_mes») no usa ningún otro parámetro.
_PERIODO_USA = {"mes": {"mes", "anio"}, "trimestre": {"t", "anio"}, "anio": {"anio"}, "rango": {"desde", "hasta"}}


@dataclass(frozen=True)
class Predefinida:
    """Vista del proyecto, igual para todos: «Por vencer este mes» = "estatus=vigente&periodo=este_mes"."""

    nombre: str
    consulta: str = ""


@dataclass(frozen=True)
class Lista:
    ruta: str
    predefinidas: tuple[Predefinida, ...] = ()
    contar: Callable | None = None
    permiso: str | None = None
    ignorar: tuple[str, ...] = ()
    # Consultas normalizadas de las predefinidas, en el mismo orden.
    consultas: tuple[str, ...] = field(default=(), compare=False)


_listas: dict[str, Lista] = {}


def _sobrantes_de_periodo(datos: QueryDict) -> set[str]:
    fuera = set()
    for clave in datos:
        if clave != "periodo" and not clave.endswith("_periodo"):
            continue
        prefijo = clave[: -len("periodo")]
        usa = _PERIODO_USA.get(datos.get(clave, ""), set())
        fuera |= {prefijo + c for c in CLAVES_PERIODO if c != "periodo" and c not in usa}
    return fuera


def normalizar(consulta, ignorar: Iterable[str] = ()) -> str:
    """Querystring estable de `consulta` (QueryDict, dict o cadena con o sin «?»): sin `page`/`pagina` ni lo de
    `ignorar`, sin valores vacíos, claves en orden alfabético y los valores de una clave repetida también."""
    if isinstance(consulta, str):
        datos = QueryDict(consulta.removeprefix("?"))
    elif isinstance(consulta, QueryDict):
        datos = consulta
    else:
        datos = QueryDict(mutable=True)
        for clave, valor in dict(consulta).items():
            datos.setlist(clave, list(valor) if isinstance(valor, list | tuple) else [valor])
    fuera = set(PARAMETROS_DE_PAGINA) | set(ignorar) | _sobrantes_de_periodo(datos)
    pares = []
    for clave in sorted(datos):
        if clave in fuera:
            continue
        valores = sorted({str(v).strip() for v in datos.getlist(clave)} - {""})
        pares += [(clave, v) for v in valores]
    return urlencode(pares)


def registrar(
    ruta: str,
    predefinidas: Iterable[Predefinida] = (),
    *,
    contar: Callable | None = None,
    permiso: str | None = None,
    ignorar: Iterable[str] = (),
) -> Lista:
    """Declara la lista con nombre de URL `ruta` (el `view_name`: «fianzas:lista»). Va en el `ready()` del proyecto.

    - `predefinidas`: las vistas del proyecto, primero en las pestañas. Una con consulta "" es «Todas».
    - `contar(request, consulta: QueryDict) -> int`: el número de cada pestaña. Corre una vez por pestaña y petición
      (se guarda en el request), así que tiene que ser barato: un `.count()` sobre la consulta ya indexada, sin
      anotaciones. Sin `contar`, las pestañas van sin número.
    - `permiso`: el de djangom.permisos para ver la lista («fianzas.ver»). Sin él, cualquier usuario con sesión.
      Quien no lo tiene no ve las pestañas ni puede guardar.
    - `ignorar`: parámetros que no definen la vista (el orden de columnas, un panel abierto).
    """
    if not ruta:
        raise ImproperlyConfigured("vistas.registrar necesita la ruta de la lista")
    predefinidas = tuple(predefinidas)
    ignorar = tuple(ignorar)
    nombres = [p.nombre for p in predefinidas]
    if len(set(nombres)) != len(nombres):
        raise ImproperlyConfigured(f"vistas.registrar({ruta!r}): predefinidas con el mismo nombre")
    lista = Lista(
        ruta,
        predefinidas,
        contar,
        permiso,
        ignorar,
        tuple(normalizar(p.consulta, ignorar) for p in predefinidas),
    )
    _listas[ruta] = lista
    return lista


def lista_de(ruta: str) -> Lista | None:
    return _listas.get(ruta)


def puede_ver(usuario, lista: Lista) -> bool:
    if not getattr(usuario, "is_authenticated", False):
        return False
    if lista.permiso is None:
        return True
    from djangom.permisos import puede

    return puede(usuario, lista.permiso)
