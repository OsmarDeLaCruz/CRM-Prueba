"""Etiquetas del inventario: `{% load djangom_inventario %}`.

{% existencias_de producto as inv %}            (lo usa djangom/inventario/del_producto.html)

Las cantidades y los costos se formatean con djangom_formato (djangom.formato).
"""

from decimal import Decimal

from django import template

from djangom import permisos

from ..apps import MODULO
from ..models import Existencia

register = template.Library()


@register.simple_tag(takes_context=True)
def existencias_de(context, producto) -> dict:
    """Lo que pinta del_producto.html: las existencias del producto por almacén y sus totales, si el usuario ve el
    módulo y el producto lleva inventario. Sin eso, `ver` es False."""
    request = context.get("request")
    usuario = getattr(request, "user", None) or context.get("user")
    vacio = {"ver": False}
    if producto is None or getattr(producto, "pk", None) is None or usuario is None or not producto.inventariable:
        return vacio
    try:
        if not permisos.puede(usuario, f"{MODULO}.ver"):
            return vacio
    except ValueError:  # el módulo no está registrado
        return vacio
    filas = list(Existencia.objects.filter(producto=producto).select_related("almacen").order_by("almacen__nombre"))
    return {
        "ver": True,
        "filas": [f for f in filas if f.cantidad or f.reservado],
        "existencia": sum((f.cantidad for f in filas), Decimal("0")),
        "apartado": sum((f.reservado for f in filas), Decimal("0")),
        "disponible": sum((f.disponible for f in filas), Decimal("0")),
    }
