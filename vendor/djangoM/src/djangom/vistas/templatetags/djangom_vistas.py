"""Pestañas de vistas guardadas y chips de filtros activos.

    {% load djangom_vistas %}
    {% vistas request %}                       pestañas de la lista de esta URL (registrada con vistas.registrar)
    {% vistas request ruta="fianzas:lista" %}  otra ruta, si la página no es la lista misma
    {% chips_filtros form %}                   chips de los filtros con valor
    {% chips_filtros form excluir="orden,q" %}

Cada etiqueta trae su CSS (y las pestañas su JS) la primera vez que sale en la página.
"""

from django import template

from ..barra import barra
from ..chips import chips

register = template.Library()


def _primera_vez(request, que: str) -> bool:
    cargados = request.__dict__.setdefault("_djangom_vistas_cargados", set())
    if que in cargados:
        return False
    cargados.add(que)
    return True


@register.inclusion_tag("djangom/vistas/_vistas.html", takes_context=True)
def vistas(context, request, ruta: str = "", etiqueta: str = "Vistas"):
    datos = barra(request, ruta or None)
    return {
        "barra": datos,
        "etiqueta": etiqueta,
        "next": request.get_full_path(),
        "estilos": datos is not None and _primera_vez(request, "css"),
    }


@register.inclusion_tag("djangom/vistas/_chips.html", takes_context=True)
def chips_filtros(context, form, excluir: str = "", etiqueta: str = "Filtros activos"):
    request = context["request"]
    lista, quitar_todo = chips(form, request.GET, [n.strip() for n in excluir.split(",") if n.strip()])
    return {
        "chips": lista,
        "quitar_todo": quitar_todo,
        "etiqueta": etiqueta,
        "estilos": bool(lista) and _primera_vez(request, "css"),
    }
