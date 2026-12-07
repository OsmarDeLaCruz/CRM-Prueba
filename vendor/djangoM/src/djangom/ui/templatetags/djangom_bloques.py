"""`{% capturar nombre %}…{% endcapturar %}`: pinta el cuerpo y lo guarda, sin espacios a los lados, en la variable
`nombre` en vez de escribirlo. Sirve para preguntar si un bloque heredable vino vacío antes de pintar su contenedor:

    {% load djangom_bloques %}
    {% capturar titulo %}{% block encabezado %}{% endblock %}{% endcapturar %}
    {% if titulo %}<h1>{{ titulo }}</h1>{% endif %}

El cuerpo ya sale con el autoescape de la página, así que lo guardado se marca seguro y no se escapa dos veces.
"""

from django import template
from django.utils.safestring import mark_safe

register = template.Library()


class CapturarNode(template.Node):
    def __init__(self, nombre, cuerpo):
        self.nombre = nombre
        self.cuerpo = cuerpo

    def render(self, context):
        context[self.nombre] = mark_safe(self.cuerpo.render(context).strip())
        return ""


@register.tag
def capturar(parser, token):
    partes = token.split_contents()
    if len(partes) != 2:
        raise template.TemplateSyntaxError("Uso: {% capturar nombre %}…{% endcapturar %}")
    cuerpo = parser.parse(("endcapturar",))
    parser.delete_first_token()
    return CapturarNode(partes[1], cuerpo)
