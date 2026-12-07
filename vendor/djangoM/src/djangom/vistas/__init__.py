"""Vistas guardadas de una lista (Smart Views de Close, vistas de Attio) y filtros activos como chips.

App de Django (`djangom.vistas`, label `djangom_vistas`). Una vista es el querystring normalizado de una lista con un
nombre: el proyecto declara las predefinidas y cada usuario guarda las suyas, para él o compartidas con el equipo.

    INSTALLED_APPS = [..., "djangom.ui", "djangom.vistas"]
    path("vistas/", include("djangom.vistas.urls")),

    # ready() de una app del proyecto
    from djangom import vistas
    vistas.registrar("fianzas:lista", [vistas.Predefinida("Todas"), vistas.Predefinida("Vigentes", "estatus=vigente")],
                     contar=contar_fianzas, permiso="fianzas.ver")

    {% load djangom_vistas %}
    {% vistas request %}
    {% chips_filtros form %}

Ajustes (`DJANGOM`): VISTAS_MAXIMO (vistas propias por lista y usuario; 50).
"""

from .registro import Lista, Predefinida, lista_de, normalizar, registrar

__all__ = ["Lista", "Predefinida", "VistaGuardada", "lista_de", "normalizar", "registrar"]


def __getattr__(nombre: str):
    if nombre == "VistaGuardada":
        from .models import VistaGuardada

        return VistaGuardada
    raise AttributeError(f"module {__name__!r} has no attribute {nombre!r}")
