"""Barra de selección múltiple de djangom.ui: {% barra_seleccion "<id>" accion=… etiqueta=… %}botones{% endbarra_seleccion %}.

Pinta djangom/ui/_barra_seleccion.html con lo que va entre las etiquetas como botones, en el mismo contexto (así llega
csrf_token). El marcado de la lista y el comportamiento están en static/djangom/ui/seleccion.js.
"""

from django import template
from django.template.base import token_kwargs
from django.utils.safestring import mark_safe

register = template.Library()

PLANTILLA = "djangom/ui/_barra_seleccion.html"
OPCIONES = {"accion", "etiqueta"}


class BarraSeleccionNode(template.Node):
    def __init__(self, formulario, opciones, nodelist):
        self.formulario = formulario
        self.opciones = opciones
        self.nodelist = nodelist

    def render(self, context):
        valores = {nombre: valor.resolve(context) for nombre, valor in self.opciones.items()}
        botones = mark_safe(self.nodelist.render(context))  # salida de plantilla: ya escapada
        plantilla = context.template.engine.get_template(PLANTILLA)
        with context.push(formulario=self.formulario.resolve(context), botones=botones, **valores):
            return plantilla.render(context)


@register.tag("barra_seleccion")
def barra_seleccion(parser, token):
    partes = token.split_contents()
    if len(partes) < 2:
        raise template.TemplateSyntaxError('barra_seleccion pide el id del formulario: {% barra_seleccion "sel" %}')
    formulario = parser.compile_filter(partes[1])
    resto = partes[2:]
    opciones = token_kwargs(resto, parser)
    if resto or set(opciones) - OPCIONES:
        raise template.TemplateSyntaxError(
            f"barra_seleccion acepta solo {', '.join(sorted(OPCIONES))} como nombre=valor"
        )
    nodelist = parser.parse(("endbarra_seleccion",))
    parser.delete_first_token()
    return BarraSeleccionNode(formulario, opciones, nodelist)
