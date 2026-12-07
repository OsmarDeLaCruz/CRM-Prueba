"""Límites de los periodos, configurables desde `settings.DJANGOM` (se leen en cada llamada, no al importar).

- `PERIODO_ANIO_MIN` (2000): primer año que acepta un filtro. Antes de eso es un dedazo (un año a medio
  teclear: 0002, 0020, 0202) que además desborda la aritmética de fechas.
- `PERIODO_ANIOS_ADELANTE` (5): años después del actual que se aceptan (hasta el 31 dic de ese año).
- `PERIODO_MAX_ANIOS_RANGO` (10): tope de un rango tecleado; None quita el tope. Un rango sin tope es
  una consulta por año pedido en cualquier cálculo que vaya año por año.
"""

from datetime import date

from django.utils import timezone

from djangom.conf import ajuste


def anio_min() -> int:
    return ajuste("PERIODO_ANIO_MIN", 2000)


def anios_adelante() -> int:
    return ajuste("PERIODO_ANIOS_ADELANTE", 5)


def max_anios_rango() -> int | None:
    return ajuste("PERIODO_MAX_ANIOS_RANGO", 10)


def limites(hoy: date | None = None) -> tuple[date, date]:
    """Primera y última fecha que acepta un filtro de periodo (para validar y para el min/max de los campos)."""
    hoy = hoy or timezone.localdate()
    return date(anio_min(), 1, 1), date(hoy.year + anios_adelante(), 12, 31)
