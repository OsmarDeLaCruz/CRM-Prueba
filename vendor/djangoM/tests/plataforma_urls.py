"""Rutas de las pruebas en navegador de las pantallas de plataforma (tests/test_automatizaciones_js.py y
tests/test_asistente_js.py): automatizaciones, asistente y confirmaciones, más la pantalla de entrada."""

from django.http import HttpResponse
from django.urls import include, path


def pantalla_de_entrada(request):
    return HttpResponse("login")


urlpatterns = [
    path("automatizaciones/", include("djangom.automatizaciones.urls")),
    path("asistente/", include("djangom.asistente.urls")),
    path("agentes/", include("djangom.acciones.urls_crm")),
    path("entrar/", pantalla_de_entrada, name="login"),
]
