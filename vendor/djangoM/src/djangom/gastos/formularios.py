"""Formularios de referencia: piden los datos y los pasan a la acción, que es la que valida las reglas y guarda."""

from django import forms
from django.contrib.auth import get_user_model

from djangom import permisos
from djangom.contactos.models import Contacto
from djangom.formato import CampoNumero
from djangom.sat import Moneda

from . import consultas
from .apps import MODULO
from .models import FormaPagoGasto


def _fecha(**kwargs) -> forms.DateField:
    return forms.DateField(widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"), **kwargs)


class GastoForm(forms.Form):
    """Con XML casi todo sale del CFDI, así que lo que puede venir de él no es obligatorio aquí."""

    categoria = forms.ModelChoiceField(queryset=None, label="Categoría")
    concepto = forms.CharField(max_length=200, required=False)
    proveedor = forms.ModelChoiceField(queryset=None, required=False, empty_label="Sin proveedor")
    fecha = _fecha(required=False)
    moneda = forms.ChoiceField(choices=Moneda.choices, initial=Moneda.MXN)
    tipo_cambio = forms.DecimalField(
        label="Tipo de cambio", required=False, max_digits=14, decimal_places=6, widget=CampoNumero()
    )
    importe = forms.DecimalField(required=False, max_digits=14, decimal_places=2, widget=CampoNumero())
    incluye_impuestos = forms.BooleanField(label="El importe incluye impuestos", required=False, initial=True)
    forma_pago = forms.ChoiceField(
        label="Forma de pago", choices=FormaPagoGasto.choices, initial=FormaPagoGasto.EMPLEADO
    )
    uuid = forms.CharField(label="Folio fiscal (UUID)", max_length=36, required=False)
    notas = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 3}))
    xml = forms.FileField(label="XML del CFDI", required=False, help_text="Sus datos mandan sobre lo capturado.")
    comprobante = forms.FileField(label="Comprobante", required=False, help_text="Ticket, foto o PDF.")
    hecho_por = forms.ModelChoiceField(queryset=None, required=False, label="Quién lo hizo", empty_label="Yo")

    def __init__(self, *args, usuario=None, gasto=None, **kwargs):
        super().__init__(*args, **kwargs)
        categorias = consultas.categorias_de(usuario)
        if gasto is not None:
            categorias = categorias | consultas.categorias_de(usuario, activas=False).filter(pk=gasto.categoria_id)
        self.fields["categoria"].queryset = categorias
        proveedores = permisos.visibles(usuario, Contacto.objects.filter(activo=True, es_proveedor=True))
        self.fields["proveedor"].queryset = proveedores.order_by("nombre", "pk")
        if gasto is None and permisos.puede(usuario, f"{MODULO}.administrar"):
            self.fields["hecho_por"].queryset = get_user_model()._default_manager.filter(is_active=True)
        else:
            del self.fields["hecho_por"]
        if gasto is not None:
            del self.fields["comprobante"]

    def datos(self) -> dict:
        """La entrada de gastos.crear o gastos.editar."""
        c = self.cleaned_data
        salida = {
            "categoria": c["categoria"].pk, "concepto": c["concepto"], "moneda": c["moneda"],
            "forma_pago": c["forma_pago"], "incluye_impuestos": c["incluye_impuestos"], "uuid": c["uuid"],
            "notas": c["notas"], "proveedor": c["proveedor"].pk if c["proveedor"] else None,
        }  # fmt: skip
        for campo in ("fecha", "tipo_cambio", "importe"):
            if c[campo] is not None:
                salida[campo] = c[campo]
        if c.get("hecho_por"):
            salida["hecho_por"] = c["hecho_por"].pk
        if c.get("xml"):
            salida["xml"] = {"nombre": c["xml"].name, "archivo": c["xml"]}
        if c.get("comprobante"):
            salida["comprobante"] = {"nombre": c["comprobante"].name, "archivo": c["comprobante"]}
        return salida


class CategoriaForm(forms.Form):
    nombre = forms.CharField(max_length=120)
    tope = forms.DecimalField(
        label="Tope por gasto (pesos)", required=False, max_digits=14, decimal_places=2, widget=CampoNumero()
    )
    exige_comprobante = forms.BooleanField(label="Exige comprobante", required=False, initial=True)
    activo = forms.BooleanField(label="Activa", required=False, initial=True)
    orden = forms.IntegerField(required=False, min_value=0, max_value=32767, initial=0)

    def datos(self) -> dict:
        c = self.cleaned_data
        return {**c, "orden": c["orden"] or 0}
