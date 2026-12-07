"""URLs de reportes: `path("reportes/", include("djangom.reportes.urls"))` en el urls.py del proyecto."""

from django.urls import path

from . import vistas

app_name = "djangom_reportes"

urlpatterns = [
    path("", vistas.catalogo, name="catalogo"),
    path("<slug:clave>/", vistas.detalle, name="detalle"),
]
