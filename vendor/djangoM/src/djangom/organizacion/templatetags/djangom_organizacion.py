from django import template

from djangom.organizacion.activa import activa, opciones_de

register = template.Library()


@register.inclusion_tag("djangom/organizacion/_selector.html", takes_context=True)
def selector_organizacion(context):
    """El selector de la activa. Vacío con menos de dos opciones: con una sola organización no hay nada que elegir."""
    request = context.get("request")
    usuario = getattr(request, "user", None)
    opciones = opciones_de(usuario) if usuario is not None and usuario.is_authenticated else []
    return {
        "opciones": opciones,
        "activa": activa(),
        "siguiente": request.get_full_path() if request else "",
        "csrf_token": context.get("csrf_token"),
    }
