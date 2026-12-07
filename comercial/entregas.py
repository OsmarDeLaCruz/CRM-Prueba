"""Existencia y tiempo de entrega de las partidas de una cotización, en el almacén de su razón social.

No hay de dónde sacar las semanas de lo que falta (el producto no tiene proveedor ni plazo): el texto parcial sale
legible en el PDF tal cual y el vendedor lo reescribe con el plazo que le den. Con existencia completa el tiempo de
entrega queda vacío: lo escribe el vendedor, y el editor y el guardado le avisan mientras falte.
"""

from dataclasses import dataclass
from decimal import Decimal

COMPRA = "Requiere compra"
COMPRA_PARCIAL = "Requiere compra parcial"


@dataclass(frozen=True)
class Plazo:
    existencia: str = ""
    aviso: str = ""
    entrega: str = ""


def _numero(cantidad: Decimal) -> str:
    return format(cantidad.normalize(), "f")


def _plazo(hay: Decimal, cantidad: Decimal) -> Plazo:
    existencia = f"Disponible: {_numero(hay)}"
    if hay >= cantidad:
        return Plazo(existencia)
    if hay <= 0:
        return Plazo(existencia, COMPRA, "")
    plural = "" if hay == 1 else "s"
    return Plazo(existencia, COMPRA_PARCIAL, f"{_numero(hay)} inmediata{plural}, el resto por confirmar")


def plazos(lineas: list[tuple], razon_social) -> list[Plazo]:
    """Un Plazo por cada (producto, cantidad). Lo inmediato de un producto repetido se reparte en orden: dos partidas no
    prometen la misma pieza. Sin producto inventariable o sin razón social no hay nada que decir."""
    from almacen import servicios as almacen

    resultado, quedan = [], {}
    for producto, cantidad in lineas:
        if razon_social is None or not producto or not producto.inventariable or not cantidad:
            resultado.append(Plazo())
            continue
        if producto.pk not in quedan:
            quedan[producto.pk] = max(almacen.disponible(producto, razon_social), Decimal("0"))
        hay = quedan[producto.pk]
        resultado.append(_plazo(hay, cantidad))
        quedan[producto.pk] = hay - min(hay, cantidad)
    return resultado
