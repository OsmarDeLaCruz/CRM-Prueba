"""Filtros propios de la tarjeta del tablero; las demás pantallas del embudo usan djangom_formato.

{% load djangom_embudo %}
{{ o.monto|dinero:o.moneda }}     → $85,000 · $1,250.50 · $3,000 USD (sin centavos si el monto es entero)
{{ dias|dias }}                    → «hoy», «1 día», «12 días»
"""

from django import template

from djangom import formato

register = template.Library()


@register.filter
def dinero(valor, moneda: str = formato.MONEDA_LOCAL) -> str:
    """En una tarjeta, «$85,000» se lee mejor que «$85,000.00»: djangom.formato.dinero sin centavos de relleno."""
    return formato.dinero(valor, moneda, centavos=False)


@register.filter
def dias(valor) -> str:
    if valor is None or valor == "":
        return "—"
    valor = int(valor)
    if valor <= 0:
        return "hoy"
    return "1 día" if valor == 1 else f"{valor} días"
