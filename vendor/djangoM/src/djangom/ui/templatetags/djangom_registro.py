"""Tags de la ficha de registro (datos en djangom.ui.registro, estilos en static/djangom/ui/registro.css):

    {% load djangom_registro %}
    {% cabecera_registro cab %}
      <a class="dm-btn" href="{% url 'editar' obj.pk %}">Editar</a>
      <button class="dm-btn dm-btn-primario" type="submit" form="f-renovar">Renovar</button>
    {% endcabecera_registro %}
    {% etapas etapas etiqueta="Etapas del trámite" %}   {# suelta, si no va dentro de la cabecera #}
    {% linea_tiempo eventos titulo="Actividad" vacio="Sin movimientos todavía." %}
    {% relacionados rel %}

Lo que va entre `cabecera_registro` y su cierre son las acciones del proyecto: se pintan a la derecha del título con el
contexto de la página (url, csrf_token, permisos). Sin acciones: `{% cabecera_registro cab %}{% endcabecera_registro %}`.
Las cuatro plantillas también sirven con {% include %} (ver el comentario de cada una).
"""

from django import template
from django.template.loader import get_template
from django.utils.safestring import mark_safe

from djangom.ui.registro import agrupar_por_dia

register = template.Library()


class NodoCabecera(template.Node):
    def __init__(self, cabecera, nodos):
        self.cabecera = cabecera
        self.nodos = nodos

    def render(self, context):
        acciones = mark_safe(self.nodos.render(context).strip())  # el render ya escapó lo que debía
        plantilla = get_template("djangom/ui/_cabecera_registro.html")
        with context.push(cab=self.cabecera.resolve(context), acciones=acciones):
            return plantilla.template.render(context)


@register.tag
def cabecera_registro(parser, token):
    partes = token.split_contents()
    if len(partes) != 2:
        raise template.TemplateSyntaxError("Uso: {% cabecera_registro cab %}…acciones…{% endcabecera_registro %}")
    nodos = parser.parse(("endcabecera_registro",))
    parser.delete_first_token()
    return NodoCabecera(parser.compile_filter(partes[1]), nodos)


@register.inclusion_tag("djangom/ui/_etapas.html")
def etapas(lista, etiqueta="Etapas"):
    return {"etapas": lista, "etiqueta": etiqueta}


@register.inclusion_tag("djangom/ui/_linea_tiempo.html")
def linea_tiempo(eventos, titulo=None, vacio="Sin actividad todavía.", hoy=None):
    return {"grupos": agrupar_por_dia(eventos, hoy), "titulo": titulo, "vacio": vacio}


@register.inclusion_tag("djangom/ui/_relacionados.html")
def relacionados(rel):
    return {"rel": rel}


@register.simple_tag
def ejemplo_registro():
    """Datos de relleno para la muestra de componentes: {% ejemplo_registro as reg %}."""
    from djangom.ui.registro import ejemplo

    return ejemplo()
