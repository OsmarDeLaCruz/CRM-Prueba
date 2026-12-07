"""Archivos estáticos con la fecha de su última modificación en la URL, para que el navegador no siga con un CSS o un JS
viejo después de un cambio (con la URL de siempre, un Ctrl+F5 en una pantalla no refresca el de las demás)."""

import os

from django import template
from django.contrib.staticfiles import finders
from django.templatetags.static import static

register = template.Library()


@register.simple_tag
def static_v(ruta: str) -> str:
    """Como `{% static %}`, con `?v=<mtime>` si el archivo se encuentra."""
    url = static(ruta)
    try:
        ruta_en_disco = finders.find(ruta)
        version = int(os.path.getmtime(ruta_en_disco)) if isinstance(ruta_en_disco, str) else 0
    except OSError:
        version = 0
    return f"{url}?v={version}" if version else url
