"""`path("sinconexion/", include("djangom.sinconexion.urls"))` en el urls.py del proyecto."""

from django.urls import path

from . import vistas

app_name = "djangom_sinconexion"
urlpatterns = [
    path("manifiesto.webmanifest", vistas.manifiesto, name="manifiesto"),
    path("sw.js", vistas.service_worker, name="service_worker"),
    path("sin-senal/", vistas.sin_senal, name="sin_senal"),
    path("dia/", vistas.dia, name="dia"),
    path("pendientes/", vistas.pendientes, name="pendientes"),
]
