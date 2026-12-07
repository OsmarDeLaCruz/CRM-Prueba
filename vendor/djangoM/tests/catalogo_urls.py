"""Rutas de las pruebas de djangom.catalogo (tests/test_catalogo*.py usan este ROOT_URLCONF)."""

from django.http import HttpResponse
from django.urls import include, path

urlpatterns = [
    path("catalogo/", include("djangom.catalogo.urls")),
    path("adjuntos/", include("djangom.adjuntos.urls")),
    path("entrar/", lambda request: HttpResponse("login"), name="login"),
]
