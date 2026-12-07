"""`{% paleta %}` pinta la paleta de comandos (diálogo, CSS y JS); `{% paleta_disparador %}` el botón de la barra.

{% load djangom_paleta %}
<header>… {% paleta_disparador %}</header>
…
{% paleta %}
"""

import re

from django import template
from django.urls import NoReverseMatch, reverse

from djangom.iconos.svg import iconos

from .. import _registro

register = template.Library()

# Íconos que la paleta puede pintar en un resultado del servidor: los de las fuentes y el de respaldo. Van en un
# <template> de la página porque el JS no arma SVG (CSP estricta, sin innerHTML de datos).
# chevron-right y arrow-right: los de «En esta página» e «Ir a» cuando el elemento no trae su propio <svg>.
ICONOS_BASE = {"search", "chevron-right", "arrow-right"}
_MAC = re.compile(r"Macintosh|Mac OS X|iPhone|iPad", re.I)


def _es_mac(request) -> bool:
    """Adivina por el User-Agent para pintar ⌘ o Ctrl sin parpadeo; paleta.js lo corrige si se equivocó."""
    if request is None:
        return True
    agente = request.META.get("HTTP_USER_AGENT", "")
    return not agente or bool(_MAC.search(agente))


@register.inclusion_tag("djangom/paleta/paleta.html", takes_context=True)
def paleta(context):
    request = context.get("request")
    url = ""
    if request is not None and request.user.is_authenticated:
        try:
            url = reverse("djangom_paleta:buscar")
        except NoReverseMatch:  # el proyecto no incluyó djangom.paleta.urls: la paleta busca solo en la página
            url = ""
    todos = iconos()
    nombres = ICONOS_BASE | {f.icono for f in _registro.fuentes() if f.icono}
    return {
        "url_buscar": url,
        "minimo": _registro.minimo(),
        "mac": _es_mac(request),
        "iconos": sorted((n, todos[n]) for n in nombres if n in todos),
    }


@register.inclusion_tag("djangom/paleta/disparador.html", takes_context=True)
def paleta_disparador(context, texto="Buscar o ejecutar…"):
    return {"texto": texto, "mac": _es_mac(context.get("request"))}
