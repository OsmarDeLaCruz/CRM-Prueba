"""Rutas de tests/test_paleta.py: la búsqueda de djangom.paleta como la incluye un proyecto y, para la prueba en
navegador, una página con `{% paleta %}` sobre djangom/base.html.
"""

from django.shortcuts import render
from django.urls import include, path


def pagina(request):
    return render(request, "pruebas/paleta.html")


urlpatterns = [
    path("paleta/", include("djangom.paleta.urls")),
    path("pagina/", pagina),
]
