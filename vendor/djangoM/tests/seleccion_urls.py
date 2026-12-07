"""Rutas de la prueba en navegador de la selección múltiple de djangom.ui (tests/test_seleccion.py): una lista con
selección y barra sobre djangom/base.html y el POST de la barra, que anota las casillas que recibió.
"""

from django.http import HttpResponse
from django.shortcuts import redirect
from django.template import engines
from django.urls import path

ESTADO: dict = {"ids": None}

PAGINA = """{% extends "djangom/base.html" %}{% load djangom_seleccion %}
{% block contenido %}
<form class="dm-filtros" id="filtros" method="get"><input type="hidden" name="enviado" value="1">
<select name="estado" data-autosubmit><option value="">Todos</option><option value="abierto">Abierto</option></select>
</form>
<div data-dm-resultados="filtros">
<table class="dm-tabla" data-dm-seleccion="sel">
<thead><tr><th class="dm-seleccion-marca"><input type="checkbox" aria-label="Todas"></th><th>Nombre</th></tr></thead>
<tbody>{% for n in nombres %}<tr data-href="/otra/"><td class="dm-seleccion-marca"><input type="checkbox" name="ids" value="{{ forloop.counter }}" form="sel" aria-label="Elegir {{ n }}"></td><td>{{ n }}</td></tr>{% endfor %}</tbody>
</table>
</div>
{% barra_seleccion "sel" accion="/seleccion/enviar/" %}<button class="dm-btn" id="reasignar">Reasignar</button>{% endbarra_seleccion %}
{% endblock %}"""


def pagina(request):
    plantilla = engines["django"].from_string(PAGINA)
    return HttpResponse(plantilla.render({"nombres": ["Ánfora", "Bruma", "Cedro", "Duna"]}, request))


def enviar(request):
    ESTADO["ids"] = request.POST.getlist("ids")
    return redirect("/seleccion/?enviado=1")


urlpatterns = [
    path("seleccion/", pagina),
    path("seleccion/enviar/", enviar),
]
