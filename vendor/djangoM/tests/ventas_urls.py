"""Rutas de las pruebas de djangom.ventas (tests/test_ventas*.py usan este ROOT_URLCONF)."""

from django.http import HttpResponse
from django.urls import include, path

urlpatterns = [
    path("ventas/", include("djangom.ventas.urls")),
    path("catalogo/", include("djangom.catalogo.urls")),
    path("contactos/", include("djangom.contactos.urls")),
    path("adjuntos/", include("djangom.adjuntos.urls")),
    path("actividades/", include("djangom.actividades.urls")),
    path("entrar/", lambda request: HttpResponse("login"), name="login"),
]
