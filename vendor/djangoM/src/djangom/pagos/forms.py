"""Formularios de pagos: el encabezado de un cobro o de un pago a proveedor, el motivo de un reverso y la aplicación de
un anticipo. Solo leen la forma de los datos: el reparto y sus reglas viven en `servicios`.

El reparto de un cobro no es un formset: cada documento con saldo trae su caja `aplicar-<pk>` y `montos_de` las lee.
"""

import uuid

from django import forms
from django.utils import timezone

from djangom.contactos.models import Contacto
from djangom.formato import dinero
from djangom.sat import FormaPago, Moneda

FECHA = forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")
DINERO = forms.TextInput(attrs={"inputmode": "decimal", "autocomplete": "off", "class": "dm-cifra"})


class CobroForm(forms.Form):
    monto = forms.CharField(label="Monto recibido", max_length=20, widget=DINERO)
    fecha = forms.DateField(label="Fecha de pago", widget=FECHA, initial=timezone.localdate)
    forma_pago = forms.ChoiceField(label="Forma de pago", choices=FormaPago.choices, initial=FormaPago.C03)
    referencia = forms.CharField(label="Referencia bancaria", max_length=100, required=False)
    moneda = forms.ChoiceField(choices=Moneda.choices[:3], initial=Moneda.MXN)
    tipo_cambio = forms.DecimalField(
        label="Tipo de cambio", max_digits=14, decimal_places=6, min_value=0, initial=1, required=False
    )
    anticipo = forms.BooleanField(
        label="Lo que sobre queda como anticipo", required=False,
        help_text="Saldo a favor del cliente, para aplicarlo a un pedido después.",
    )  # fmt: skip
    notas = forms.CharField(widget=forms.Textarea(attrs={"rows": 2}), required=False)
    # Llave del recibo: un reenvío del mismo formulario devuelve el recibo ya hecho (servicios._registrar).
    grupo = forms.UUIDField(widget=forms.HiddenInput, initial=uuid.uuid4)


class PagoProveedorForm(CobroForm):
    # Con empty_label propio: el de Django 6.1 («- Select an option -») no trae traducción al español.
    contacto = forms.ModelChoiceField(
        label="Proveedor", queryset=Contacto.objects.none(), empty_label="Elige el proveedor"
    )
    field_order = ["contacto", "monto", "fecha", "forma_pago", "referencia", "moneda", "tipo_cambio", "anticipo"]

    def __init__(self, *args, proveedores=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["contacto"].queryset = proveedores if proveedores is not None else Contacto.objects.none()
        self.fields["monto"].label = "Monto pagado"
        self.fields["anticipo"].label = "Lo que sobre queda como anticipo al proveedor"
        self.fields["anticipo"].help_text = ""
        self.fields["anticipo"].initial = True


def montos_de(datos, pendientes) -> list | None:
    """[(documento, texto del monto)] de las cajas `aplicar-<pk>` llenas, en el orden de `pendientes`. None si todas
    están vacías: el servicio reparte solo, del que vence primero al último."""
    elegidos = []
    for p in pendientes:
        texto = (datos.get(f"aplicar-{p.documento.pk}") or "").strip()
        if texto:
            elegidos.append((p.documento, texto))
    return elegidos or None


class MotivoForm(forms.Form):
    motivo = forms.CharField(
        label="Motivo", max_length=500, widget=forms.Textarea(attrs={"rows": 3}),
        error_messages={"required": "Escribe el motivo del reverso."},
    )  # fmt: skip


class DevolucionForm(forms.Form):
    """Dinero que regresa al contacto (servicios.registrar_devolucion). `origen` es «favor» (sus anticipos sin aplicar)
    o el pk de un documento pagado de más; las opciones las da la vista con lo que de veras se puede devolver."""

    FAVOR = "favor"

    origen = forms.ChoiceField(label="De dónde sale", choices=())
    monto = forms.CharField(label="Monto a devolver", max_length=20, widget=DINERO)
    fecha = forms.DateField(label="Fecha de la devolución", widget=FECHA, initial=timezone.localdate)
    forma_pago = forms.ChoiceField(label="Forma de pago", choices=FormaPago.choices, initial=FormaPago.C03)
    referencia = forms.CharField(label="Referencia bancaria", max_length=100, required=False)
    notas = forms.CharField(label="Motivo", widget=forms.Textarea(attrs={"rows": 2}), required=False)
    grupo = forms.UUIDField(widget=forms.HiddenInput, initial=uuid.uuid4)

    def __init__(self, *args, a_favor=None, documentos=(), moneda="MXN", **kwargs):
        super().__init__(*args, **kwargs)
        self.documentos = {str(p.documento.pk): p for p in documentos}
        opciones = []
        if a_favor:
            opciones.append((self.FAVOR, f"Saldo a favor · {dinero(a_favor, moneda)}"))
        opciones += [
            (pk, f"{p.titulo} · pagado de más {dinero(-p.saldo, moneda)}") for pk, p in self.documentos.items()
        ]
        self.fields["origen"].choices = opciones

    def documento(self):
        """El documento elegido, o None si sale del saldo a favor."""
        p = self.documentos.get(self.cleaned_data["origen"])
        return p.documento if p is not None else None


class AplicarForm(forms.Form):
    documento = forms.TypedChoiceField(label="Pedido", coerce=int, choices=())
    monto = forms.CharField(max_length=20, widget=DINERO)
    # Llave de la aplicación: un reenvío del mismo formulario devuelve la que ya se hizo (servicios.aplicar_anticipo).
    grupo = forms.UUIDField(widget=forms.HiddenInput, initial=uuid.uuid4)

    def __init__(self, *args, pendientes=(), **kwargs):
        super().__init__(*args, **kwargs)
        self.pendientes = {p.documento.pk: p for p in pendientes}
        self.fields["documento"].choices = [(p.documento.pk, f"{p.titulo} · debe ${p.saldo:,.2f}") for p in pendientes]
