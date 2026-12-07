"""`{% barra_superior migas %}…{% endbarra_superior %}`: la barra de djangom/ui/_barra_superior.html con lo que va a
la derecha escrito como bloque de plantilla (el disparador de la paleta, un aviso), sin armar HTML en la vista.

    {% load djangom_menu %}
    {% barra_superior migas %}
      <button type="button" class="dm-btn" data-dm-paleta-abrir>Buscar <kbd>⌘K</kbd></button>
    {% endbarra_superior %}

`migas` es una lista de (texto, url|None); la última es la página actual. El cuerpo se pinta con el contexto de la
página y su autoescape, así que lo que lleve de variables ya va escapado.
"""

from django import template
from django.utils.safestring import mark_safe

register = template.Library()


@register.simple_tag(takes_context=True)
def riel_fijo(context) -> bool:
    """`{% riel_fijo as fijo %}`: si la persona dejó el menú fijo (djangom.ui.preferencias.riel_fijo)."""
    from djangom.ui.preferencias import riel_fijo as fijo

    request = context.get("request")
    return fijo(request) if request is not None else False


class BarraSuperiorNode(template.Node):
    def __init__(self, migas, cuerpo):
        self.migas = migas
        self.cuerpo = cuerpo

    def render(self, context):
        extremo = mark_safe(self.cuerpo.render(context).strip())
        migas = self.migas.resolve(context) if self.migas else None
        plantilla = context.template.engine.get_template("djangom/ui/_barra_superior.html")
        return plantilla.render(context.new({"migas": migas, "extremo": extremo}))


@register.tag
def barra_superior(parser, token):
    partes = token.split_contents()
    if len(partes) > 2:
        raise template.TemplateSyntaxError("{% barra_superior [migas] %} recibe a lo más un argumento: las migas.")
    migas = parser.compile_filter(partes[1]) if len(partes) == 2 else None
    cuerpo = parser.parse(("endbarra_superior",))
    parser.delete_first_token()
    return BarraSuperiorNode(migas, cuerpo)
