"""Formularios de remisiones: cabecera, partidas (formset) y las acciones del detalle."""

from datetime import timedelta
from decimal import Decimal

from django import forms
from django.utils import timezone
from djangom.catalogo.models import Producto
from djangom.contactos.models import Contacto

from nucleo.models import RazonSocial

from .models import CON_DEVOLUCION, Remision

FECHA = forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")
CABECERA = ("cliente", "fecha", "tipo", "fecha_limite_devolucion", "oc_cliente", "entregar_en", "moneda",
            "tipo_cambio", "mostrar_precios", "aplica_iva", "observaciones")  # fmt: skip


class RemisionForm(forms.ModelForm):
    razon_social = forms.ModelChoiceField(
        label="Razón social", queryset=RazonSocial.objects.none(), empty_label="Elige la razón social",
        error_messages={"required": "Elige la razón social."},
    )  # fmt: skip

    class Meta:
        model = Remision
        fields = CABECERA
        labels = {"cliente": "Cliente", "fecha": "Fecha", "tipo": "Tipo de remisión",
                  "fecha_limite_devolucion": "Límite de devolución", "oc_cliente": "Orden de compra del cliente",
                  "entregar_en": "Dirección de entrega", "moneda": "Moneda", "tipo_cambio": "Tipo de cambio a MXN",
                  "mostrar_precios": "Mostrar precios en la remisión", "aplica_iva": "Aplicar IVA",
                  "observaciones": "Observaciones"}  # fmt: skip
        widgets = {"fecha": FECHA, "fecha_limite_devolucion": FECHA,
                   "entregar_en": forms.Textarea(attrs={"rows": 2}), "observaciones": forms.Textarea(attrs={"rows": 2}),
                   "tipo_cambio": forms.NumberInput(attrs={"step": "0.0001", "min": "0"})}  # fmt: skip
        error_messages = {"cliente": {"required": "Elige el cliente."}}

    def __init__(self, *args, editando=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["razon_social"].queryset = RazonSocial.objects.activas()
        self.fields["cliente"].queryset = Contacto.objects.filter(es_cliente=True, activo=True).order_by("nombre")
        self.fields["cliente"].empty_label = "Elige el cliente"
        self.fields["fecha_limite_devolucion"].help_text = "Solo préstamo y prueba; por defecto, 15 días."
        if editando:
            # El folio es de la razón social: no cambia al corregir.
            self.fields["razon_social"].disabled = True
        self.order_fields(["razon_social", *CABECERA])

    def clean(self):
        datos = super().clean()
        if datos.get("tipo") in CON_DEVOLUCION and not datos.get("fecha_limite_devolucion"):
            datos["fecha_limite_devolucion"] = (datos.get("fecha") or timezone.localdate()) + timedelta(days=15)
        if datos.get("moneda") == "MXN":
            datos["tipo_cambio"] = Decimal("1")
        return datos


class PartidaForm(forms.Form):
    """Un renglón: con código del catálogo aparta material; sin código es partida libre."""

    codigo = forms.CharField(label="Código", max_length=40, required=False,
                             widget=forms.TextInput(attrs={"list": "op-productos", "autocomplete": "off"}))
    descripcion = forms.CharField(label="Descripción", required=False, widget=forms.Textarea(attrs={"rows": 2}))
    cantidad = forms.DecimalField(label="Cantidad", max_digits=14, decimal_places=4, required=False,
                                  widget=forms.NumberInput(attrs={"step": "0.001", "min": "0"}))
    precio_unitario = forms.DecimalField(label="Precio unitario", max_digits=14, decimal_places=4, required=False,
                                         min_value=0, widget=forms.NumberInput(attrs={"step": "0.0001", "min": "0"}))
    partida_venta = forms.IntegerField(required=False, widget=forms.HiddenInput)
    series = forms.CharField(label="Números de serie", required=False, max_length=2000,
                             widget=forms.TextInput(attrs={"placeholder": "SN-0001, SN-0002", "autocomplete": "off"}))

    def clean(self):
        datos = super().clean()
        datos["numeros_serie"] = [s.strip()[:80] for s in (datos.get("series") or "").split(",") if s.strip()]
        codigo = (datos.get("codigo") or "").strip()
        datos["producto"] = None
        if codigo:
            producto = Producto.objects.filter(codigo__iexact=codigo, activo=True).first()
            if producto is None and not (datos.get("descripcion") or "").strip():
                self.add_error("codigo", "No hay un producto con ese código.")
            datos["producto"] = producto
        vacia = not codigo and not (datos.get("descripcion") or "").strip()
        if not vacia and not datos.get("cantidad"):
            self.add_error("cantidad", "Escribe la cantidad.")
        elif datos.get("cantidad") is not None and datos["cantidad"] <= 0 and not vacia:
            self.add_error("cantidad", "La cantidad debe ser mayor que cero.")
        datos["vacia"] = vacia
        return datos


PartidasFormSet = forms.formset_factory(PartidaForm, extra=0, min_num=1, validate_min=False)


class FacturaForm(forms.Form):
    factura = forms.CharField(label="Folio de la factura", max_length=60,
                              error_messages={"required": "Escribe el folio de la factura."})


class RecibidoForm(forms.Form):
    recibido_por = forms.CharField(label="Nombre completo de quien recibe", max_length=160)
    firma = forms.CharField(widget=forms.HiddenInput, required=False)

    def clean_firma(self):
        from .forms_equipos import png_de_data_url

        return png_de_data_url(self.cleaned_data.get("firma") or "")
