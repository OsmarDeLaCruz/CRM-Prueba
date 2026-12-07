from django import forms
from djangom.pagos.forms import CobroForm as CobroBase

from nucleo.roles import usuarios_que_venden

from .models import BaseTabulador, EsquemaComision, TipoEsquema, TramoComision


class CobroForm(CobroBase):
    """Moneda y tipo de cambio son los de la venta; lo que sobre no se vuelve anticipo: se rechaza."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for campo in ("moneda", "tipo_cambio", "anticipo", "notas"):
            del self.fields[campo]


class EsquemaForm(forms.ModelForm):
    class Meta:
        model = EsquemaComision
        fields = ["nombre", "tipo", "momento", "porcentaje", "porcentaje_utilidad", "base_tabulador", "vendedor", "activo",
                  "condiciones"]  # fmt: skip
        widgets = {"condiciones": forms.Textarea(attrs={"rows": 3})}
        labels = {"activo": "Activo"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["base_tabulador"].required = False  # solo la usa el tabulador
        self.fields["vendedor"].queryset = usuarios_que_venden(conservar=[self.instance.vendedor_id])
        self.fields["vendedor"].empty_label = "Esquema general"
        self.fields["vendedor"].label_from_instance = lambda u: u.get_full_name() or u.get_username()
        self.fields["vendedor"].help_text = "Sin vendedor, aplica a quien no tenga uno propio."

    def clean_base_tabulador(self):
        return self.cleaned_data.get("base_tabulador") or BaseTabulador.UTILIDAD


class TramoForm(forms.ModelForm):
    class Meta:
        model = TramoComision
        fields = ["utilidad_desde", "porcentaje"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.instance.pk:
            # Sin los valores por defecto del modelo, una fila que nadie tocó cuenta como vacía y no se valida.
            self.initial = {}
            for campo in self.fields.values():
                campo.initial = None


class TramosFormSet(forms.BaseInlineFormSet):
    """El tabulador de un esquema: sin tramos repetidos y, si el esquema es de tabulador, al menos uno."""

    def clean(self):
        if any(self.errors):
            return
        desde = [f.cleaned_data["utilidad_desde"] for f in self.forms
                 if f.cleaned_data and not f.cleaned_data.get("DELETE") and "utilidad_desde" in f.cleaned_data]  # fmt: skip
        if len(desde) != len(set(desde)):
            raise forms.ValidationError("Hay dos tramos que empiezan en el mismo % de utilidad.")
        self.hay_tramos = bool(desde)
        super().clean()


def tramos_formset(*args, instance=None, **kwargs):
    clase = forms.inlineformset_factory(EsquemaComision, TramoComision, form=TramoForm, formset=TramosFormSet,
                                        extra=3, can_delete=True)  # fmt: skip
    return clase(*args, instance=instance, prefix="tramos", **kwargs)


def exigir_tramos(form, formset) -> None:
    """Un esquema de tabulador sin tramos no pagaría nada: se pide al menos uno."""
    if form.cleaned_data.get("tipo") == TipoEsquema.TABULADOR and not getattr(formset, "hay_tramos", False):
        form.add_error("tipo", "Agrega al menos un tramo al tabulador.")
