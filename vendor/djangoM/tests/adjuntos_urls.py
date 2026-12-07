"""Rutas de las pruebas de djangom.adjuntos (tests/test_adjuntos.py usa este ROOT_URLCONF)."""

from django.http import HttpResponse
from django.shortcuts import render
from django.urls import include, path

from djangom import permisos
from tests.app_prueba.models import Ficha


def ficha(request, pk):
    """Una ficha con su include de adjuntos: así lo usa la página de detalle de un CRM."""
    return render(request, "pruebas/ficha_adjuntos.html", {"ficha": permisos.obtener(request.user, Ficha, pk=pk)})


def entrar(request):
    return HttpResponse("login")


urlpatterns = [
    path("adjuntos/", include("djangom.adjuntos.urls")),
    path("fichas/<int:pk>/", ficha, name="ficha"),
    path("entrar/", entrar, name="login"),
]
