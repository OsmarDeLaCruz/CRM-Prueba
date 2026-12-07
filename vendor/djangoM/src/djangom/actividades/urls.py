"""Rutas de djangom.actividades. El proyecto las incluye donde quiera:

path("actividades/", include("djangom.actividades.urls")),
"""

from django.urls import path

from . import vistas

app_name = "djangom_actividades"

urlpatterns = [
    path("", vistas.agenda, name="agenda"),
    path("nueva/", vistas.nueva, name="nueva"),
    path("<int:pk>/", vistas.detalle, name="detalle"),
    path("<int:pk>/editar/", vistas.editar, name="editar"),
    path("<int:pk>/completar/", vistas.completar, name="completar"),
    path("<int:pk>/reprogramar/", vistas.reprogramar, name="reprogramar"),
    path("<int:pk>/cancelar/", vistas.cancelar, name="cancelar"),
]
