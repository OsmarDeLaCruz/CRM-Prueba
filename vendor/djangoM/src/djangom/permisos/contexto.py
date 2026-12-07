"""Context processor: `permisos` con el menú de módulos visibles, el rol a la vista y si es administrador.

    TEMPLATES[0]["OPTIONS"]["context_processors"] += ["djangom.permisos.contexto.permisos"]

    {% for m in permisos.modulos %}<a href="{{ m.href }}">{{ m.nombre }}</a>{% endfor %}
    <span>{{ permisos.rol }}</span>

Nada se consulta hasta que la plantilla lo pinta, y una sola vez por petición: un parcial de htmx (una búsqueda por
tecla) que no trae el menú no paga sus consultas (Creativo, ConteosMenu).
"""

from dataclasses import dataclass
from functools import cached_property

from django.urls import reverse

from .nucleo import es_admin, modulos_visibles, nivel_de, nombre_rol, rol_de


@dataclass(frozen=True)
class EntradaMenu:
    clave: str
    nombre: str
    href: str
    nivel: str


class MenuPermisos:
    def __init__(self, usuario):
        self.usuario = usuario

    @cached_property
    def modulos(self) -> list[EntradaMenu]:
        return [
            EntradaMenu(m.clave, m.nombre, reverse(m.url) if m.url else "", nivel_de(self.usuario, m.clave))
            for m in modulos_visibles(self.usuario)
        ]

    @cached_property
    def rol(self) -> str:
        return nombre_rol(self.usuario)

    @cached_property
    def clave_rol(self) -> str:
        rol = rol_de(self.usuario)
        return rol.clave if rol else ""

    @cached_property
    def es_admin(self) -> bool:
        return es_admin(self.usuario)


def permisos(request):
    usuario = getattr(request, "user", None)
    if usuario is None or not usuario.is_authenticated:
        return {}
    return {"permisos": MenuPermisos(usuario)}
