"""Formularios de referencia: piden los datos y los pasan a la acción, que es la que valida las reglas y guarda."""

from django import forms

from . import consultas, fuentes
from .acciones import MES
from .models import Modo


def _fecha(**kwargs) -> forms.DateField:
    return forms.DateField(widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"), **kwargs)


def _texto_decimal(valor) -> str | None:
    return None if valor is None else str(valor)


def _personas() -> list[tuple]:
    return [(u.pk, consultas.nombre_de(u)) for u in consultas.personas()]


class ReglaForm(forms.Form):
    nombre = forms.CharField(max_length=120)
    comisionista = forms.TypedChoiceField(required=False, coerce=int, empty_value=None)
    fuente = forms.ChoiceField(required=False)
    categoria = forms.CharField(required=False, max_length=60, label="Categoría")
    modo = forms.ChoiceField(choices=Modo.choices)
    porcentaje = forms.DecimalField(required=False, help_text="Por ciento: 12.5 es 12.5 %.")
    monto = forms.DecimalField(required=False, help_text="Fijo por cada base positiva.")
    vigente_desde = _fecha(label="Vigente desde")
    vigente_hasta = _fecha(required=False, label="Vigente hasta", help_text="Vacío: sigue vigente.")
    nota = forms.CharField(required=False, max_length=200)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["comisionista"].choices = [("", "General: todas las personas"), *_personas()]
        self.fields["fuente"].choices = [("", "Todas"), *((f.nombre, f.etiqueta) for f in fuentes.todas())]

    def datos(self) -> dict:
        d = self.cleaned_data
        return {
            **d, "porcentaje": _texto_decimal(d["porcentaje"]), "monto": _texto_decimal(d["monto"]),
            "vigente_desde": d["vigente_desde"].isoformat(),
            "vigente_hasta": d["vigente_hasta"].isoformat() if d["vigente_hasta"] else None,
        }  # fmt: skip


class AjusteForm(forms.Form):
    comisionista = forms.TypedChoiceField(coerce=int)
    mes = forms.RegexField(MES, help_text="AAAA-MM. Tiene que estar abierto.")
    monto = forms.DecimalField(help_text="Con signo: positivo suma y negativo resta.")
    motivo = forms.CharField(max_length=500, widget=forms.Textarea(attrs={"rows": 3}))
    referencia = forms.CharField(required=False, max_length=200)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["comisionista"].choices = _personas()

    def datos(self) -> dict:
        return {**self.cleaned_data, "monto": str(self.cleaned_data["monto"])}
