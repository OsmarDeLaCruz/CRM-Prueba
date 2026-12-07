"""Rutas para las pruebas de djangom.actividades (tests/test_actividades.py usa este ROOT_URLCONF): las del módulo y
una ficha de Persona con el include de actividades, como la pondría un proyecto."""

from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.template import engines
from django.urls import include, path

from tests.app_prueba.models import Persona

FICHA = (
    '{% extends "djangom/base.html" %}{% block title %}{{ persona }}{% endblock %}'
    "{% block encabezado %}{{ persona }}{% endblock %}"
    '{% block contenido %}{% include "djangom/actividades/del_objeto.html" with objeto=persona %}{% endblock %}'
)


def ficha_persona(request, pk):
    persona = get_object_or_404(Persona, pk=pk)
    plantilla = engines["django"].from_string(FICHA)
    return HttpResponse(plantilla.render({"persona": persona}, request))


urlpatterns = [
    path("actividades/", include("djangom.actividades.urls")),
    path("personas/<int:pk>/", ficha_persona, name="persona"),
]
