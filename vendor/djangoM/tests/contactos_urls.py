"""Rutas de las pruebas de djangom.contactos (tests/test_contactos_*.py usan este ROOT_URLCONF)."""

from django.contrib import admin
from django.http import HttpResponse
from django.urls import include, path


def entrar(request):
    return HttpResponse("login")


urlpatterns = [
    path("contactos/", include("djangom.contactos.urls")),
    path("adjuntos/", include("djangom.adjuntos.urls")),
    path("actividades/", include("djangom.actividades.urls")),
    path("admin/", admin.site.urls),
    path("entrar/", entrar, name="login"),
]
