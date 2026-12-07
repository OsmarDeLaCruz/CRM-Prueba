"""Rutas de djangom.vistas. El proyecto las incluye una vez:

path("vistas/", include("djangom.vistas.urls")),
"""

from django.urls import path

from . import vistas

app_name = "djangom_vistas"

urlpatterns = [
    path("guardar/", vistas.guardar, name="guardar"),
    path("<int:pk>/editar/", vistas.editar, name="editar"),
    path("<int:pk>/borrar/", vistas.borrar, name="borrar"),
]
