"""Rutas de las pruebas de djangom.asistente."""

from django.http import HttpResponse
from django.urls import include, path


def entrar(request):
    return HttpResponse("login")


urlpatterns = [
    path("asistente/", include("djangom.asistente.urls")),
    path("agentes/", include("djangom.acciones.urls_crm")),
    path("entrar/", entrar, name="login"),
]
