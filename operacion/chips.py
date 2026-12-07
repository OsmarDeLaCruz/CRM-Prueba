"""Formularios que describen los filtros GET de las listas de operación para {% chips_filtros %} de djangom.vistas.

Las vistas leen request.GET a mano (filtrar); estos formularios no validan nada: solo dan a cada parámetro su
etiqueta y el texto de su valor, para pintar los chips de filtros activos. Mismos nombres que los <select> de la lista.
"""

from django import forms
from djangom.contactos.models import Contacto

from .forms_ot import operativos
from .models import EstadoActa, EstadoOT, EstadoRemision, TipoOT, TipoRemision


def _asignables():
    return [("sin", "Sin asignar"), ("yo", "Asignadas a mí"),
            *((str(u.pk), u.get_full_name()) for u in operativos())]  # fmt: skip


def _clientes():
    return forms.ModelChoiceField(label="Cliente", queryset=Contacto.objects.all(), required=False)


class FiltrosOT(forms.Form):
    q = forms.CharField(label="Buscar", required=False)
    estado = forms.ChoiceField(label="Estado", required=False,
                               choices=[("abiertas", "Abiertas (sin terminar)"), *EstadoOT.choices])  # fmt: skip
    tipo = forms.ChoiceField(label="Tipo", choices=TipoOT.choices, required=False)
    asignado = forms.ChoiceField(label="Asignada a", choices=_asignables, required=False)
    cliente = _clientes()


class FiltrosEquipos(forms.Form):
    q = forms.CharField(label="Buscar", required=False)
    estado = forms.ChoiceField(label="Estado", choices=EstadoActa.choices, required=False)
    cliente = _clientes()


class FiltrosRemisiones(forms.Form):
    q = forms.CharField(label="Buscar", required=False)
    tipo = forms.ChoiceField(label="Tipo", choices=TipoRemision.choices, required=False)
    estado = forms.ChoiceField(label="Estado", required=False,
                               choices=[*EstadoRemision.choices, ("pendiente_facturar", "Pendiente de facturar"),
                                        ("salida_pendiente", "Salida pendiente (por descontar)")])  # fmt: skip
    cliente = _clientes()
