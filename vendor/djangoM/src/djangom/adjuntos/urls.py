"""URLs de adjuntos: `path("adjuntos/", include("djangom.adjuntos.urls"))` en el urls.py del proyecto."""

from django.urls import path

from . import vistas

app_name = "djangom_adjuntos"

urlpatterns = [
    path("de/<int:ct>/<str:oid>/", vistas.objeto, name="objeto"),
    path("de/<int:ct>/<str:oid>/subir/", vistas.subir, name="subir"),
    path("de/<int:ct>/<str:oid>/zip/", vistas.descargar_zip, name="zip"),
    path("<int:pk>/", vistas.descargar, name="descargar"),
    path("<int:pk>/reemplazar/", vistas.reemplazar, name="reemplazar"),
    path("<int:pk>/archivar/", vistas.archivar, name="archivar"),
]
