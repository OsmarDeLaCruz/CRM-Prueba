"""`{% icon "nombre" %}`: un <svg> de trazo de djangom.iconos.svg (o de DJANGOM["ICONOS_EXTRA"]).

    {% load djangom_iconos %}
    {% icon "phone" %}
    {% icon "check" "ico sm" %}
    {% icon "alert" clase="ico" tamano=16 estilo="color:var(--ok)" %}

Siempre aria-hidden: el ícono no se lee, el nombre accesible lo pone el botón o el texto de al lado.
"""

from django import template
from django.conf import settings
from django.utils.html import format_html
from django.utils.safestring import mark_safe

from djangom.conf import ajuste
from djangom.iconos.svg import iconos

register = template.Library()


@register.simple_tag
def icon(nombre: str, clase: str | None = None, tamano=None, estilo: str = ""):
    """<svg> de trazo, sin relleno y del color del texto (currentColor).

    `clase` por defecto es DJANGOM["ICONOS_CLASE"] (vacía si el proyecto no la fija); `tamano` pone width y height
    en px. Un nombre que no existe es un error en DEBUG, para verlo al escribir la plantilla, y en producción no
    pinta nada en vez de tumbar la página.
    """
    cuerpo = iconos().get(nombre)
    if cuerpo is None:
        if settings.DEBUG:
            raise template.TemplateSyntaxError(
                f'Ícono desconocido: "{nombre}". Usa uno de djangom.iconos.svg.ICONOS o agrégalo a ICONOS_EXTRA.'
            )
        return ""
    clase = ajuste("ICONOS_CLASE", "") if clase is None else clase
    attrs = ""
    if clase:
        attrs += format_html(' class="{}"', clase)
    if tamano:
        attrs += format_html(' width="{}" height="{}"', tamano, tamano)
    if estilo:
        attrs += format_html(' style="{}"', estilo)
    return mark_safe(
        f'<svg viewBox="0 0 24 24"{attrs} fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"'
        f' stroke-linejoin="round" aria-hidden="true" focusable="false">{cuerpo}</svg>'
    )
