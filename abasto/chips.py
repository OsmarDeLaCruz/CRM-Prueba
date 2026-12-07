"""Formularios que describen los filtros GET de las listas de compras para {% chips_filtros %} de djangom.vistas.

Las vistas leen request.GET a mano (filtrar); estos formularios no validan nada: dan a cada parámetro su etiqueta y
el texto de su valor para pintar los chips de filtros activos. Mismos nombres que los <select> de cada lista.
"""

from django import forms
from djangom.contactos.models import Contacto

from .models import EstadoSolicitud, OrigenSolicitud, Urgencia


def _estados_oc():
    from .vistas_ordenes import ESTADOS  # vistas_ordenes importa este módulo

    return ESTADOS


class FiltrosOrdenes(forms.Form):
    q = forms.CharField(label="Buscar", required=False)
    proveedor = forms.ModelChoiceField(Contacto.objects.all(), label="Proveedor", required=False)
    estado = forms.ChoiceField(label="Estado", choices=_estados_oc, required=False)


class FiltrosSolicitudes(forms.Form):
    q = forms.CharField(label="Buscar", required=False)
    estado = forms.ChoiceField(label="Estado", choices=EstadoSolicitud.choices, required=False)
    urgencia = forms.ChoiceField(label="Urgencia", choices=Urgencia.choices, required=False)
    origen = forms.ChoiceField(label="Origen", choices=OrigenSolicitud.choices, required=False)
