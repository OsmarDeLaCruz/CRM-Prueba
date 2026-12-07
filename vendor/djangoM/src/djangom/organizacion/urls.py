"""URLs de organizaciones: `path("organizaciones/", include("djangom.organizacion.urls"))` en el urls.py del proyecto."""

from django.urls import path

from . import vistas

app_name = "djangom_organizacion"

urlpatterns = [
    path("", vistas.listado, name="listado"),
    path("nueva/", vistas.nueva, name="nueva"),
    path("elegir/", vistas.elegir, name="elegir"),
    path("<int:pk>/", vistas.detalle, name="detalle"),
    path("<int:pk>/editar/", vistas.editar, name="editar"),
    path("<int:pk>/activo/", vistas.cambiar_activo, name="activo"),
    path("<int:pk>/miembros/", vistas.miembros, name="miembros"),
    path("<int:pk>/huerfanos/", vistas.huerfanos, name="huerfanos"),
]
