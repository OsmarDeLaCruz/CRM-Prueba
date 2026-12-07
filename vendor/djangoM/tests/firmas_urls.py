"""Rutas de las pruebas de djangom.firmas (tests/test_firmas.py y tests/test_firmas_navegador.py)."""

from django.http import HttpResponse
from django.urls import include, path


def entrar(request):
    return HttpResponse("login")


urlpatterns = [
    path("firmas/", include("djangom.firmas.urls")),
    path("entrar/", entrar, name="login"),
]
