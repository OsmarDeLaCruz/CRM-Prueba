"""De dónde sale lo que comisiona: el proyecto registra sus fuentes y el núcleo no sabe de qué giro son."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import date
from decimal import Decimal


@dataclass(frozen=True)
class Base:
    """Una cosa que comisiona. `clave` no cambia nunca dentro de su fuente: es lo que hace idempotente el recálculo.
    `monto` en la moneda base del CRM; negativo si resta (una devolución). `fecha` decide la regla vigente y el mes.
    `comisionista_id` None no genera fila: se cuenta como pendiente. `categoria` es lo que las reglas pueden pedir.
    `fechas_revertidas`: en la base negativa que deja devuelta por completo su venta, las fechas de las bases positivas
    que deja sin efecto; el cálculo descuenta el fijo que pagó cada una con la regla de su fecha (ver `calculo.monto_de`).
    En cualquier otra, vacía."""

    clave: str
    fecha: date
    monto: Decimal
    comisionista_id: int | None
    categoria: str = ""
    referencia: str = ""
    fechas_revertidas: tuple[date, ...] = ()

    def __post_init__(self):
        if not isinstance(self.monto, Decimal):
            raise TypeError(f"El monto de la base {self.clave} tiene que ser Decimal, no {type(self.monto).__name__}.")


def _ninguna(claves: list[str]) -> dict[str, date]:
    return {}


@dataclass(frozen=True)
class Fuente:
    """`bases(desde, hasta, organizacion)` da las bases con `fecha` en ese rango y de esa organización (None: las sin
    organización), sin las revertidas. `revertidas(claves)` da {clave: fecha del reverso} de las que se revirtieron."""

    nombre: str
    etiqueta: str
    bases: Callable[[date, date, object], Iterable[Base]]
    revertidas: Callable[[list[str]], dict[str, date]] = _ninguna


_FUENTES: dict[str, Fuente] = {}


def registrar_fuente(nombre: str, etiqueta: str, bases, revertidas=None) -> Fuente:
    """En el ready() del proyecto. Un nombre repetido es un error: dos fuentes con el mismo nombre compartirían claves."""
    if nombre in _FUENTES:
        raise ValueError(f"La fuente de comisiones {nombre!r} ya está registrada.")
    fuente = Fuente(nombre, etiqueta, bases, revertidas or _ninguna)
    _FUENTES[nombre] = fuente
    return fuente


def todas() -> list[Fuente]:
    return list(_FUENTES.values())


def obtener(nombre: str) -> Fuente | None:
    return _FUENTES.get(nombre)
