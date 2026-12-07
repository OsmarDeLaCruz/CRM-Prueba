"""Formularios de las facturas de proveedor (Compras › Facturas): alta con su razón social, sus partidas, filtro de la
lista e historial por proveedor. El alta reutiliza el formulario de djangom.compras (XML, PDF, montos, órdenes) con el
proveedor como lista (coebsa no publica el autocompletar de djangoM) y las órdenes de las empresas de la cuenta."""

from django import forms
from djangom.compras.forms import FacturaForm
from djangom.compras.models import EstadoFactura, OrdenCompra
from djangom.contactos.models import Contacto

from nucleo.empresa import de_mis_empresas
from nucleo.models import RazonSocial

FECHA = forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")


def _proveedores():
    return Contacto.objects.filter(es_proveedor=True, activo=True).order_by("nombre")


class FacturaCoebsaForm(FacturaForm):
    razon_social = forms.ModelChoiceField(RazonSocial.objects.none(), label="Razón social que la recibe",
                                          error_messages={"required": "Elige la razón social."})  # fmt: skip
    proveedor = forms.ModelChoiceField(Contacto.objects.none(), label="Proveedor", required=False,
                                       empty_label="Con XML, sale del RFC del emisor")  # fmt: skip

    def __init__(self, *args, usuario=None, **kwargs):
        forms.Form.__init__(self, *args, **kwargs)  # sin el __init__ de djangoM: sus consultas son de su módulo
        self.fields["razon_social"].queryset = de_mis_empresas(RazonSocial.objects.activas(), usuario, "pk")
        self.fields["proveedor"].queryset = _proveedores()
        ordenes = OrdenCompra.objects.filter(estado__in=["enviada", "recibida_parcial", "recibida"])
        self.fields["ordenes"].queryset = (de_mis_empresas(ordenes, usuario, "coebsa__razon_social")
                                           .select_related("proveedor").order_by("-fecha", "-pk"))  # fmt: skip
        self.fields["ordenes"].label_from_instance = lambda o: f"{o.folio} · {o.proveedor.nombre}"
        self.order_fields(["razon_social", "xml", "pdf", "proveedor", "ordenes"])


class PartidaFacturaForm(forms.Form):
    codigo = forms.CharField(label="Código", max_length=40, required=False,
                             widget=forms.TextInput(attrs={"list": "ab-productos", "autocomplete": "off"}))  # fmt: skip
    descripcion = forms.CharField(label="Descripción", max_length=300, required=False)
    cantidad = forms.DecimalField(label="Cantidad", max_digits=14, decimal_places=4, required=False, min_value=0)
    costo_unitario = forms.DecimalField(label="Costo unitario", max_digits=14, decimal_places=4, required=False,
                                        min_value=0)  # fmt: skip

    def clean(self):
        datos = super().clean()
        algo = (datos.get("codigo") or "").strip() or (datos.get("descripcion") or "").strip()
        if algo and not datos.get("cantidad"):
            self.add_error("cantidad", "Escribe la cantidad.")
        if algo and datos.get("costo_unitario") is None:
            self.add_error("costo_unitario", "Escribe el costo unitario.")
        datos["vacia"] = not algo
        return datos


PartidasFacturaFormSet = forms.formset_factory(PartidaFacturaForm, extra=3)


class FiltroFacturas(forms.Form):
    q = forms.CharField(label="Buscar", required=False, max_length=80)
    proveedor = forms.ModelChoiceField(Contacto.objects.none(), label="Proveedor", required=False,
                                       empty_label="Todos")  # fmt: skip
    estado = forms.ChoiceField(label="Estado", required=False,
                               choices=[("", "Todos"), ("vencidas", "Vencidas"), *EstadoFactura.choices])  # fmt: skip

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["proveedor"].queryset = _proveedores()


class HistorialForm(forms.Form):
    proveedor = forms.ModelChoiceField(Contacto.objects.none(), label="Proveedor",
                                       error_messages={"required": "Elige el proveedor."})  # fmt: skip

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["proveedor"].queryset = Contacto.objects.filter(es_proveedor=True).order_by("nombre")
