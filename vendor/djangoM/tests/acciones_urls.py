"""Rutas de las pruebas de djangom.acciones fase 2 (REST y pantallas)."""

from django.http import HttpResponse
from django.urls import include, path


def entrar(request):
    return HttpResponse("login")


urlpatterns = [
    path("api/acciones/", include("djangom.acciones.urls")),
    path("agentes/", include("djangom.acciones.urls_crm")),
    path("entrar/", entrar, name="login"),
]
