"""Piezas comunes de los reportes: filtros leídos, resultado y conversión a pesos."""

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from djangom.exportar import Columna

from nucleo.montos import a_mxn

CERO = Decimal("0")


@dataclass
class Filtros:
    desde: date
    hasta: date
    razon: object = None  # nucleo.RazonSocial o None (todas)
    vendedor: object = None  # usuario o None (todos)
    clave: str = ""
    agrupar: str = "producto"
    corte: date | None = None
    tipo_ot: str = ""  # operacion.TipoOT o "" (todos)


@dataclass
class Resultado:
    columnas: list[Columna]
    filas: list[dict]
    totales: dict | None = None
    grafica: tuple[str, list[tuple[str, float]], str] | None = None  # (título, [(etiqueta, valor)], "columnas|barras")
    avisos: list[str] = field(default_factory=list)
    enlace: str = ""  # clave de la columna que lleva enlace (la fila trae "_url")


class Pesos:
    """Suma montos a pesos y cuenta los documentos sin tipo de cambio (no se esconden: se avisa)."""

    def __init__(self):
        self.sin_tipo = 0

    def __call__(self, monto, moneda, tipo_cambio) -> Decimal:
        valor = a_mxn(monto, moneda, tipo_cambio)
        if valor is None:
            self.sin_tipo += 1
            return CERO
        return valor

    def avisos(self) -> list[str]:
        if not self.sin_tipo:
            return []
        n = self.sin_tipo
        return [f"{n} documento{'s' if n != 1 else ''} en otra moneda sin tipo de cambio: no suma{'n' if n != 1 else ''} a los pesos."]


def totales(filas, columnas, etiqueta_en: str, sumar: list[str]) -> dict:
    total = {etiqueta_en: "Total"}
    for clave in sumar:
        total[clave] = sum((f.get(clave) or 0 for f in filas), 0)
    return total


def nombre(usuario) -> str:
    if usuario is None:
        return "Sin vendedor"
    return usuario.get_full_name() or usuario.get_username()


def agrupar(filas, llave):
    grupos = defaultdict(list)
    for f in filas:
        grupos[llave(f)].append(f)
    return grupos


def url(nombre_url: str, *args) -> str:
    """La URL o "" si la pantalla de otra área aún no existe en esta rama."""
    from django.urls import NoReverseMatch, reverse

    try:
        return reverse(nombre_url, args=args)
    except NoReverseMatch:
        return ""
