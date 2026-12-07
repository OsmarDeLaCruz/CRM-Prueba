"""Filtros de formato de todas las pantallas: `{% load djangom_formato %}`. La regla de cada uno vive en
djangom.formato (ahí están los ejemplos); aquí se registran, y `cuando` y `hace` le ponen su marcado <time>."""

from datetime import datetime

from django import template
from django.utils.html import format_html

from djangom import fechas, formato
from djangom.texto import minuscula_inicial

register = template.Library()

register.filter("cantidad", formato.cantidad)
register.filter("precio", formato.precio)
register.filter("dinero", formato.dinero)
register.filter("dinero_compacto", formato.dinero_compacto)
register.filter("porcentaje", formato.porcentaje)
register.filter("fecha_corta", formato.fecha_corta)
register.filter("fecha_hora", formato.fecha_hora)
register.filter("numero_campo", formato.numero_campo)
register.filter("minuscula_inicial", minuscula_inicial)


def _tiempo(valor, con_urgencia: bool):
    relativa = formato.relativa(valor)
    if relativa is None:
        return ""
    fecha = formato._local(valor)
    fecha = fecha.date() if isinstance(fecha, datetime) else fecha
    texto, urgencia = relativa
    if not con_urgencia:
        return format_html(
            '<time class="dm-cuando" datetime="{}" title="{}">{}</time>',
            fecha.isoformat(),
            fechas.fecha_corta(fecha),
            texto,
        )
    return format_html(
        '<time class="dm-cuando" datetime="{}" title="{}" data-urgencia="{}">{}</time>',
        fecha.isoformat(),
        fechas.fecha_corta(fecha),
        urgencia,
        texto,
    )


@register.filter
def cuando(valor):
    """<time class="dm-cuando" datetime="2026-11-04" title="4 nov 2026" data-urgencia="pronto">En 3 días</time>.
    El texto y la urgencia los da formato.relativa (hoy en la hora local); ui.css colorea según data-urgencia.
    Vacío si no es fecha."""
    return _tiempo(valor, con_urgencia=True)


@register.filter
def hace(valor):
    """Como `cuando` pero sin data-urgencia, en la tinta tenue: para actividad pasada (último contacto, creado), donde
    `cuando` la pinta en rojo como si estuviera vencida. «Hace 3 días», «Hoy»; la fecha exacta en title."""
    return _tiempo(valor, con_urgencia=False)
