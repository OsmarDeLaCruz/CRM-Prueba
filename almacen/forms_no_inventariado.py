"""Formularios del material no inventariado: filtro de la lista, entrada, salida y conversión a inventariado."""

from django import forms
from djangom.contactos.models import Contacto

from .models import EstadoSalidaNoInv

FECHA = forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")
ESTADOS_LISTA = [("", "Todos"), ("con_existencia", "Con existencia"), ("reservado", "Con salidas por entregar"),
                 ("sin_existencia", "Sin existencia")]  # fmt: skip


class FiltroNoInventariado(forms.Form):
    q = forms.CharField(label="Buscar", required=False, max_length=120)
    estado = forms.ChoiceField(label="Estado", choices=ESTADOS_LISTA, required=False)


class MovimientoForm(forms.Form):
    """Entrada o salida. La OT y la remisión se escriben por folio (vistas_no_inventariado las resuelve)."""

    cantidad = forms.DecimalField(label="Cantidad", min_value=0.0001, max_digits=14, decimal_places=4,
                                  widget=forms.NumberInput(attrs={"step": "0.001", "min": "0"}))  # fmt: skip
    fecha = forms.DateField(label="Fecha", required=False, widget=FECHA)
    motivo = forms.CharField(label="Motivo", max_length=300, required=False)
    cliente = forms.ModelChoiceField(Contacto.objects.none(), label="Cliente", required=False, empty_label="Sin cliente")
    orden_trabajo = forms.CharField(label="Orden de trabajo (folio)", max_length=30, required=False)
    remision = forms.CharField(label="Remisión (folio)", max_length=30, required=False)
    foto = forms.ImageField(label="Foto de evidencia", required=False,
                            widget=forms.ClearableFileInput(attrs={"accept": "image/*", "capture": "environment"}))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["cliente"].queryset = Contacto.objects.filter(es_cliente=True, activo=True).order_by("nombre")


class AvanzarForm(forms.Form):
    foto = forms.ImageField(label="Foto de evidencia", required=False,
                            widget=forms.ClearableFileInput(attrs={"accept": "image/*", "capture": "environment"}))


class ConvertirForm(forms.Form):
    cantidad = forms.DecimalField(label="Cantidad inicial", min_value=0, max_digits=14, decimal_places=4,
                                  widget=forms.NumberInput(attrs={"step": "0.001", "min": "0"}))  # fmt: skip
    costo = forms.DecimalField(label="Costo unitario", min_value=0, max_digits=14, decimal_places=4, required=False,
                               widget=forms.NumberInput(attrs={"step": "0.0001", "min": "0"}))  # fmt: skip


SIGUIENTE_TEXTO = {EstadoSalidaNoInv.RESERVADO: "Pasar a pendiente de entrega",
                   EstadoSalidaNoInv.PENDIENTE: "Marcar entregado"}  # fmt: skip
