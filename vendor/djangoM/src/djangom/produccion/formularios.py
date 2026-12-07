"""Formularios de referencia. Las reglas viven en servicios y las aplica la acción; aquí solo se captura."""

from django import forms
from django.contrib.auth import get_user_model

from djangom.catalogo.models import Producto
from djangom.inventario.models import Almacen

from .models import EstadoOrden


class OrdenForm(forms.Form):
    """El alta y la edición. Ya liberada, los campos congelados no se ofrecen."""

    producto = forms.ModelChoiceField(Producto.objects.none())
    cantidad = forms.DecimalField(max_digits=14, decimal_places=4, min_value=0)
    almacen_materiales = forms.ModelChoiceField(Almacen.objects.none(), label="Almacén de materiales", required=False)
    almacen_destino = forms.ModelChoiceField(Almacen.objects.none(), label="Almacén de destino", required=False)
    venta = forms.IntegerField(widget=forms.HiddenInput, required=False)
    responsable = forms.ModelChoiceField(get_user_model().objects.none(), required=False)
    fecha_compromiso = forms.DateField(required=False, widget=forms.DateInput(attrs={"type": "date"}))
    notas = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 3}))

    CONGELADOS = ("producto", "cantidad", "almacen_materiales", "almacen_destino", "venta")

    def __init__(self, *args, orden=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["producto"].queryset = Producto.objects.filter(activo=True, inventariable=True).order_by("codigo")
        self.fields["almacen_materiales"].queryset = Almacen.objects.filter(activo=True)
        self.fields["almacen_destino"].queryset = Almacen.objects.filter(activo=True)
        self.fields["responsable"].queryset = get_user_model().objects.filter(is_active=True).order_by("username")
        self.orden = orden
        if orden is not None and orden.estado != EstadoOrden.BORRADOR:
            for campo in self.CONGELADOS:
                del self.fields[campo]

    def datos(self) -> dict:
        """La entrada de produccion.crear o produccion.editar."""
        limpios = self.cleaned_data
        salida = {}
        for campo in self.fields:
            valor = limpios.get(campo)
            salida[campo] = getattr(valor, "pk", valor) if campo != "notas" else (valor or "")
        if self.orden is None:
            return {k: v for k, v in salida.items() if v not in (None, "")}
        for campo in ("almacen_materiales", "almacen_destino"):
            if campo in salida and salida[campo] is None:
                del salida[campo]
        return salida


class EtapaForm(forms.Form):
    nombre = forms.CharField(max_length=60)
    orden = forms.IntegerField(min_value=0, initial=0)
    tono = forms.ChoiceField(choices=[(t, t.capitalize()) for t in ("neutro", "activo", "aviso", "bien", "error")])
