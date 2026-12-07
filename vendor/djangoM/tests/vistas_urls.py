"""Rutas para las pruebas de djangom.vistas (tests/test_vistas.py usa este ROOT_URLCONF): las del módulo y una lista de
registros con filtros, pestañas y chips, como la pondría un proyecto. La lista se registra en la prueba."""

from django import forms
from django.contrib.auth import get_user_model
from django.shortcuts import render
from django.urls import include, path

ESTADOS = [("", "Todos"), ("abierto", "Abierto"), ("cerrado", "Cerrado"), ("pausa", "En pausa")]


class FiltrosForm(forms.Form):
    q = forms.CharField(label="Buscar", required=False, widget=forms.TextInput(attrs={"type": "search"}))
    estado = forms.MultipleChoiceField(label="Estado", choices=ESTADOS[1:], required=False)
    etapa = forms.ChoiceField(label="Etapa", choices=ESTADOS, required=False)
    responsable = forms.ModelChoiceField(label="Responsable", queryset=get_user_model().objects.all(), required=False)
    urgente = forms.BooleanField(label="Urgente", required=False)
    vence = forms.DateField(label="Vence", required=False, widget=forms.DateInput(attrs={"type": "date"}))
    orden = forms.CharField(required=False, widget=forms.HiddenInput)
    vista = forms.CharField(label="Columnas", required=False, widget=forms.TextInput(attrs={"data-dm-sin-chip": ""}))


PLANTILLA = "pruebas/lista_vistas.html"


def lista(request):
    form = FiltrosForm(request.GET)
    form.is_valid()
    return render(request, PLANTILLA, {"form": form})


urlpatterns = [
    path("vistas/", include("djangom.vistas.urls")),
    path("registros/", lista, name="registros"),
]
