"""`{% if user|puede:"ventas.editar" %}`: el mismo `puede` de las vistas, en la plantilla.

    {% load djangom_permisos %}
    {% if user|puede:"ventas.editar" %}<button>Editar</button>{% endif %}

Un módulo o nivel que no existe es un error en DEBUG, para verlo al escribir la plantilla; en producción niega (no
pinta el botón) en vez de tumbar la página.
"""

from django import template
from django.conf import settings

from djangom.permisos.nucleo import puede as _puede

register = template.Library()


@register.filter
def puede(usuario, permiso: str) -> bool:
    try:
        return _puede(usuario, permiso)
    except ValueError:
        if settings.DEBUG:
            raise
        return False
