"""Montos de COEBSA: una sola función por concepto, todas sobre djangom.impuestos (nunca se recalcula en plantillas).

- `montos(lineas, …)`: subtotal, descuento, IVA y total de un documento propio (remisión, costo de venta).
- `a_mxn(monto, moneda, tipo_cambio)`: el monto en pesos, o None si falta el tipo de cambio (no 0: un 0 escondería
  la venta en los reportes, defecto 1 del inicio del original).
- `tipo_cambio_de(moneda)`: el de los parámetros del sistema.
- `margen(ingreso, costo)`: porcentaje de utilidad sobre el ingreso, a 2 decimales.

Los casos dorados están en nucleo/tests/test_montos.py.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from django.core.exceptions import ValidationError
from djangom.impuestos import ErrorImpuestos, Partida, calcular

CERO = Decimal("0")
CENTAVO = Decimal("0.01")
NO_OBJETO = {"objeto_impuesto": "01"}


@dataclass(frozen=True)
class Montos:
    subtotal: Decimal
    descuento: Decimal
    iva: Decimal
    total: Decimal


def etiqueta_iva(tasa) -> str:
    """16.00 -> "16". djangom.impuestos solo admite 16, 8 y 0."""
    tasa = Decimal(tasa).normalize()
    etiqueta = format(tasa, "f")
    if etiqueta not in {"16", "8", "0"}:
        raise ValidationError(f"Tasa de IVA no soportada: {etiqueta} %. Usa 16, 8 o 0.")
    return etiqueta


def fiscal_iva(aplica_iva: bool, tasa_iva) -> dict:
    """La configuración fiscal de djangom.impuestos para un documento con IVA parejo (remisión, cotización): con IVA,
    la tasa del documento en todas sus partidas; sin él, «no objeto de impuesto»."""
    return {"objeto_impuesto": "02", "iva": etiqueta_iva(tasa_iva)} if aplica_iva else dict(NO_OBJETO)


def montos(
    lineas: Iterable[tuple],
    *,
    moneda: str = "MXN",
    tasa_iva=Decimal("16"),
    aplica_iva: bool = True,
    descuento_porcentaje=None,
) -> Montos:
    """`lineas` son (cantidad, precio_unitario). Sin IVA, las partidas van como «no objeto de impuesto».
    Sin líneas, todo en cero."""
    lineas = [(Decimal(c), Decimal(p)) for c, p in lineas if Decimal(c) > 0]
    if not lineas:
        return Montos(CERO, CERO, CERO, CERO)
    fiscal = fiscal_iva(aplica_iva, tasa_iva)
    descuento = Decimal(descuento_porcentaje) if descuento_porcentaje else None
    try:
        documento = calcular(
            [Partida(c, p, fiscal, descuento_porcentaje=descuento) for c, p in lineas], moneda=moneda
        )
    except ErrorImpuestos as error:
        raise ValidationError(str(error)) from None
    return Montos(documento.subtotal, documento.descuento, documento.total_traslados, documento.total)


def a_mxn(monto, moneda: str, tipo_cambio=None) -> Decimal | None:
    if monto is None:
        return None
    monto = Decimal(monto)
    if moneda == "MXN":
        return monto.quantize(CENTAVO, rounding=ROUND_HALF_UP)
    if not tipo_cambio or Decimal(tipo_cambio) <= 0:
        return None
    return (monto * Decimal(tipo_cambio)).quantize(CENTAVO, rounding=ROUND_HALF_UP)


def equivalente_mxn(monto, moneda: str) -> Decimal | None:
    """El monto en pesos para mostrar bajo uno en otra moneda (el tipo de cambio de los parámetros, como el forecast);
    None si ya es MXN o falta el tipo de cambio."""
    if moneda == "MXN":
        return None
    return a_mxn(monto, moneda, tipo_cambio_de(moneda))


def tipo_cambio_de(moneda: str) -> Decimal:
    from .models import Parametros

    if moneda == "MXN":
        return Decimal("1")
    parametros = Parametros.actuales()
    return {"USD": parametros.tc_usd, "EUR": parametros.tc_eur}.get(moneda, CERO)


def margen(ingreso, costo) -> Decimal | None:
    ingreso, costo = Decimal(ingreso or 0), Decimal(costo or 0)
    if ingreso <= 0:
        return None
    return ((ingreso - costo) / ingreso * 100).quantize(CENTAVO, rounding=ROUND_HALF_UP)
