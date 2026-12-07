"""Formularios de referencia: piden los datos y los pasan a la acción, que es la que valida las reglas y guarda."""

from django import forms
from django.urls import reverse_lazy

from djangom import permisos
from djangom.contactos.forms import ResponsableField
from djangom.contactos.models import Contacto
from djangom.ui.widgets import Autocompletar

from . import consultas
from .models import PaqueteHoras, Proyecto, estados_cerrados


def _fecha(**kwargs) -> forms.DateField:
    return forms.DateField(widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"), **kwargs)


def _horas(label: str = "Horas") -> forms.DecimalField:
    return forms.DecimalField(label=label, widget=forms.NumberInput(attrs={"step": "0.25", "inputmode": "decimal"}))


def _proyectos_abiertos(usuario):
    return permisos.visibles(usuario, Proyecto.objects.exclude(estado__in=estados_cerrados())).select_related("contacto")


class ProyectoForm(forms.ModelForm):
    responsable = ResponsableField(queryset=None, required=False, empty_label="Sin responsable")
    miembros = forms.ModelMultipleChoiceField(queryset=None, required=False, label="Miembros")
    inicio = _fecha(required=False)
    fin = _fecha(required=False)

    class Meta:
        model = Proyecto
        fields = ["contacto", "nombre", "responsable", "miembros", "inicio", "fin"]
        widgets = {
            "contacto": Autocompletar(reverse_lazy("djangom_contactos:buscar"), placeholder="Escribe un nombre o RFC"),
        }

    def __init__(self, *args, usuario=None, contacto=None, **kwargs):
        super().__init__(*args, **kwargs)
        visibles = permisos.visibles(usuario, Contacto.objects.filter(activo=True))
        if self.instance.pk:
            visibles = visibles | Contacto.objects.filter(pk=self.instance.contacto_id)
        self.fields["contacto"].queryset = visibles.order_by("nombre", "pk")
        if contacto is not None:
            self.fields["contacto"].widget = forms.HiddenInput()
            self.initial["contacto"] = contacto.pk
        personas = consultas.personas()
        self.fields["responsable"].queryset = personas
        self.fields["miembros"].queryset = personas
        self.fields["miembros"].label_from_instance = consultas.nombre_de

    def datos(self) -> dict:
        d = self.cleaned_data
        return {
            "contacto": d["contacto"].pk, "nombre": d["nombre"], "inicio": d["inicio"], "fin": d["fin"],
            "responsable": d["responsable"].pk if d["responsable"] else None,
            "miembros": [m.pk for m in d["miembros"]],
        }  # fmt: skip


class PaqueteForm(forms.ModelForm):
    horas = _horas("Horas contratadas")
    inicio = _fecha(label="Vigente desde")
    vence = _fecha(label="Vigente hasta", required=False, help_text="Sin fecha, no caduca.")

    class Meta:
        model = PaqueteHoras
        fields = ["horas", "inicio", "vence", "notas"]
        widgets = {"notas": forms.Textarea(attrs={"rows": 3})}


class HorasForm(forms.Form):
    """Alta, entre los proyectos abiertos que ve. `persona` solo si puede cargar a otros; la acción lo revisa."""

    proyecto = forms.ModelChoiceField(queryset=None, empty_label="Elige un proyecto")
    persona = ResponsableField(queryset=None, required=False, empty_label="Yo")
    fecha = _fecha()
    horas = _horas()
    facturable = forms.BooleanField(required=False, initial=True)
    descripcion = forms.CharField(label="Descripción", required=False, widget=forms.Textarea(attrs={"rows": 3}))

    def __init__(self, *args, usuario=None, puede_cargar_a_otros=False, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["proyecto"].queryset = _proyectos_abiertos(usuario)
        if puede_cargar_a_otros:
            self.fields["persona"].queryset = consultas.personas()
        else:
            del self.fields["persona"]

    def datos(self) -> dict:
        d = self.cleaned_data
        persona = d.get("persona")
        return {
            "proyecto": d["proyecto"].pk, "fecha": d["fecha"], "horas": d["horas"], "descripcion": d["descripcion"],
            "facturable": d["facturable"], "persona": persona.pk if persona else None,
        }  # fmt: skip


class CorregirForm(forms.Form):
    proyecto = forms.ModelChoiceField(queryset=None, empty_label=None)
    fecha = _fecha()
    horas = _horas()
    facturable = forms.BooleanField(required=False)
    descripcion = forms.CharField(label="Descripción", required=False, widget=forms.Textarea(attrs={"rows": 3}))
    motivo = forms.CharField(label="Motivo de la corrección", max_length=500)

    def __init__(self, *args, usuario=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["proyecto"].queryset = _proyectos_abiertos(usuario)

    def datos(self) -> dict:
        return {**self.cleaned_data, "proyecto": self.cleaned_data["proyecto"].pk}


class MotivoForm(forms.Form):
    motivo = forms.CharField(max_length=500)
