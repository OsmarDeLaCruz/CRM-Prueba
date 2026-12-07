"""Filtros de las plantillas de operación."""

from django import template

register = template.Library()


@register.filter
def get_item(diccionario, clave):
    """`{{ tonos|get_item:acta.estado }}`: el valor de un dict por una clave variable."""
    return diccionario.get(clave, "") if hasattr(diccionario, "get") else ""
