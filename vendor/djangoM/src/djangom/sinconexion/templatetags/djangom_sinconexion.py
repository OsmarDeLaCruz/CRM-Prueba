"""`{% sinconexion_cabecera %}` en el <head>, después de los scripts de djangom/ui (en `{% block cabeza %}`): manifiesto,
meta de iOS, CSS y los scripts que registran el service worker, el indicador y la cola.
`{% sinconexion_descargar %}`: el botón de «descargar mi día» (cualquier `[data-dm-sc-descargar]` sirve)."""

from django import template
from django.templatetags.static import static
from django.urls import reverse

from .. import ajustes

register = template.Library()


@register.inclusion_tag("djangom/sinconexion/cabecera.html")
def sinconexion_cabecera():
    return {
        "manifiesto": reverse("djangom_sinconexion:manifiesto"),
        "color": ajustes.color_tema(),
        "nombre": ajustes.manifiesto()["short_name"],
        "icono_ios": ajustes.icono_ios(),
        "config": ajustes.configuracion_pagina(),
        "css": static("djangom/sinconexion/sinconexion.css"),
    }


@register.inclusion_tag("djangom/sinconexion/descargar.html")
def sinconexion_descargar(texto="Descargar mi día"):
    return {"texto": texto}
