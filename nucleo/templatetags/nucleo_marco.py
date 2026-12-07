"""`{% migas_del_marco as migas %}`: las migas de la barra superior (área › pantalla) más la miga propia de la página.

Una ficha pone su miga final en el contexto de la vista, como `miga`: un texto («COT-0012») o una lista de
(texto, url|None) para varias. Sin `miga`, la barra dice solo área › pantalla. Ver nucleo.marco.migas.
"""

from django import template

from ..marco import migas

register = template.Library()


@register.simple_tag(takes_context=True)
def migas_del_marco(context):
    marco = context.get("marco")
    if not marco:
        return []
    return migas(marco.menu, context.get("miga"))
