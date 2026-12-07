"""Rutas para tests/test_web_cuenta.py: el login de djangom.web y las pantallas de la cuenta propia."""

from django.http import HttpResponse
from django.urls import include, path

from djangom.web.vistas import Entrar, Salir


def inicio(request):
    return HttpResponse("inicio")


urlpatterns = [
    path("", inicio, name="inicio"),
    path("entrar/", Entrar.as_view(), name="login"),
    path("salir/", Salir.as_view(), name="logout"),
    path("cuenta/", include("djangom.web.urls_cuenta")),
]
