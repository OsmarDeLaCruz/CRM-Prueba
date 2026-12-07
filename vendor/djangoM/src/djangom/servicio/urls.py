"""URLs de servicio: `path("servicio/", include("djangom.servicio.urls"))` en el urls.py del proyecto."""

from django.urls import include, path

from . import vistas
from .tablero import TableroServicio

app_name = "djangom_servicio"

urlpatterns = [
    path("", vistas.lista, name="lista"),
    path("tablero/", include(TableroServicio.rutas("tablero"))),  # «tablero/» y «tablero/mover/»
    path("exportar/", vistas.exportar, name="exportar"),
    path("indicadores/", vistas.ver_indicadores, name="indicadores"),
    path("nuevo/", vistas.nuevo, name="nuevo"),
    path("<int:pk>/", vistas.detalle, name="detalle"),
    path("<int:pk>/editar/", vistas.editar, name="editar"),
    path("<int:pk>/comentar/", vistas.comentar, name="comentar"),
    path("<int:pk>/asignar/", vistas.asignar, name="asignar"),
    path("<int:pk>/tomar/", vistas.tomar, name="tomar"),
    path("<int:pk>/estado/", vistas.cambiar_estado, name="estado"),
    path("<int:pk>/prioridad/", vistas.cambiar_prioridad, name="prioridad"),
    path("<int:pk>/reabrir/", vistas.reabrir, name="reabrir"),
]
