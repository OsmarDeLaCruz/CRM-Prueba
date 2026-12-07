"""Opciones de un <select> de usuarios pintadas en Python:

    {% load djangom_opciones %}
    <select name="responsable"><option value="">Todos</option>{% opciones_usuarios responsables filtros.responsable %}</select>

Banco de carga (2026-10-31): con 450 cuentas, el {% for %} con un <option> por usuario costaba más que la tabla entera
del listado. Instanciaba cada User y pasaba su pk por localize. Aquí se leen cuatro columnas y el HTML se arma de una vez.
"""

from django import template
from django.contrib.auth import get_user_model
from django.db.models import QuerySet
from django.utils.html import format_html_join

register = template.Library()


def filas_usuarios(usuarios):
    """(pk, nombre que se muestra): el nombre completo o, si no hay, el de usuario (como get_full_name|default)."""
    modelo = get_user_model()
    campos = {f.name for f in modelo._meta.get_fields()}
    if isinstance(usuarios, QuerySet) and {"first_name", "last_name"} <= campos:
        for pk, nombre, apellido, usuario in usuarios.values_list(
            "pk", "first_name", "last_name", modelo.USERNAME_FIELD
        ):
            yield pk, f"{nombre} {apellido}".strip() or usuario
        return
    for u in usuarios:
        yield u.pk, (u.get_full_name() if hasattr(u, "get_full_name") else "").strip() or u.get_username()


@register.simple_tag
def opciones_usuarios(usuarios, elegido=None):
    """Un <option> por usuario, con `selected` en el de pk `elegido` (número o texto: llega de GET o de la vista)."""
    elegido = "" if elegido is None else str(elegido)
    return format_html_join(
        "", '<option value="{}"{}>{}</option>', ((pk, " selected" if str(pk) == elegido else "", texto)
                                                 for pk, texto in filas_usuarios(usuarios))
    )  # fmt: skip
