"""Etiquetas de actividades: `{% load djangom_actividades %}`.

{% actividades_vencidas as n %}{% if n %}<span class="dm-chip" data-tono="error">{{ n }}</span>{% endif %}
{% actividades_de objeto as act %}            (lo usa djangom/actividades/del_objeto.html)
{{ actividad|cuando }}                         «Venció ayer», «Hoy · 10:30», «jueves 22 oct»
{{ objeto|ref_actividad }}                     «app.modelo:pk» para ?objeto= del alta
"""

from django import template
from django.utils import timezone

from djangom import permisos
from djangom.fechas import dia_largo as _dia_largo

from .. import servicios
from ..apps import MODULO
from ..models import Estado, orden

register = template.Library()

_CACHE = "_djangom_actividades_vencidas"


@register.simple_tag(takes_context=True)
def actividades_vencidas(context) -> int:
    """Las vencidas a cargo del usuario de la petición, para el menú. Una consulta por petición."""
    request = context.get("request")
    usuario = getattr(request, "user", None) or context.get("user")
    if usuario is None or not getattr(usuario, "is_authenticated", False):
        return 0
    if request is not None and hasattr(request, _CACHE):
        return getattr(request, _CACHE)
    numero = servicios.conteo_vencidas(usuario)
    if request is not None:
        setattr(request, _CACHE, numero)
    return numero


@register.simple_tag(takes_context=True)
def actividades_de(context, objeto, cerradas: int = 5) -> dict:
    """Lo que pinta del_objeto.html: pendientes del objeto que el usuario ve, las últimas `cerradas` y si puede
    agendar. Sin objeto guardado, vacío."""
    request = context.get("request")
    usuario = getattr(request, "user", None) or context.get("user")
    vacio = {"pendientes": [], "cerradas": [], "puede_ver": False, "puede_editar": False, "ref": "", "hoy": None}
    if objeto is None or getattr(objeto, "pk", None) is None or usuario is None:
        return vacio
    try:
        puede_ver = permisos.puede(usuario, f"{MODULO}.ver")
        puede_editar = permisos.puede(usuario, f"{MODULO}.editar")
    except ValueError:  # el módulo no está registrado
        return vacio
    if not puede_ver:
        return vacio
    qs = servicios.del_objeto(objeto, servicios.visibles(usuario)).select_related("responsable")
    return {
        "pendientes": list(qs.filter(estado=Estado.PENDIENTE).order_by(*orden())),
        "cerradas": list(qs.exclude(estado=Estado.PENDIENTE).order_by("-cerrada_en", "-pk")[:cerradas]),
        "puede_ver": True,
        "puede_editar": puede_editar,
        "ref": servicios.ref_de(objeto),
        "hoy": timezone.localdate(),
    }


@register.filter
def cuando(actividad, hoy=None) -> str:
    return servicios.cuando(actividad, hoy) if actividad is not None else ""


@register.filter
def dia_largo(fecha) -> str:
    """«jueves 1 oct» (con el año si no es el de hoy): djangom.fechas.dia_largo."""
    return _dia_largo(fecha)


@register.filter
def ref_actividad(objeto) -> str:
    return servicios.ref_de(objeto) if objeto is not None and getattr(objeto, "pk", None) is not None else ""


@register.filter
def nombre(usuario) -> str:
    return servicios.nombre_de(usuario)
