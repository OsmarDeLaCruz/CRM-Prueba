"""La cuenta de un gasto, y solo aquí: una partida de `djangom.impuestos` (un gasto es un importe, no una lista de
conceptos) y su conversión a pesos."""

from dataclasses import dataclass
from decimal import Decimal

from djangom.impuestos import Partida, calcular
from djangom.impuestos.calculo import redondear

UNO = Decimal("1")


@dataclass(frozen=True)
class Importes:
    subtotal: Decimal
    descuento: Decimal
    traslados: Decimal
    retenciones: Decimal
    total: Decimal
    total_mxn: Decimal


def en_pesos(total: Decimal, tipo_cambio: Decimal) -> Decimal:
    return redondear(total * tipo_cambio, 2)


def calcular_importes(
    importe: Decimal, fiscal, *, incluye_impuestos: bool = True, moneda: str = "MXN", tipo_cambio: Decimal = UNO,
    redondeo: str = "partida",
) -> Importes:  # fmt: skip
    """`importe` con impuestos (lo que dice un ticket) o sin ellos. ErrorImpuestos si `fiscal` no sirve."""
    documento = calcular(
        [Partida(UNO, importe, fiscal, precio_incluye_impuestos=incluye_impuestos)], redondeo=redondeo, moneda=moneda
    )
    return Importes(
        documento.subtotal, documento.descuento, documento.total_traslados, documento.total_retenciones,
        documento.total, en_pesos(documento.total, tipo_cambio),
    )  # fmt: skip


def de_cfdi(cfdi) -> Importes:
    """Lo que dice el CFDI, sin recalcular: el comprobante timbrado manda."""
    return Importes(
        cfdi.subtotal, cfdi.descuento, cfdi.total_traslados, cfdi.total_retenciones, cfdi.total,
        en_pesos(cfdi.total, cfdi.tipo_cambio),
    )  # fmt: skip
