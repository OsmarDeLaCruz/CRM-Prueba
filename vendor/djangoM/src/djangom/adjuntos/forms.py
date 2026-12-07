"""Formularios de subir y reemplazar. La revisión del archivo es de servicios.revisar; aquí solo la forma."""

from django import forms

from .models import TipoDocumento


class _VariosArchivos(forms.ClearableFileInput):
    allow_multiple_selected = True


class ArchivosField(forms.FileField):
    """Uno o varios archivos en un solo input (cimejal ArchivosField)."""

    widget = _VariosArchivos

    def clean(self, data, initial=None):
        lista = data if isinstance(data, (list, tuple)) else [data] if data else []
        if not lista and self.required:
            raise forms.ValidationError("Elige al menos un archivo.", code="required")
        return [super(ArchivosField, self).clean(d, initial) for d in lista]


class SubirForm(forms.Form):
    archivos = ArchivosField(label="Archivos")
    tipo = forms.ModelChoiceField(
        label="Documento", queryset=TipoDocumento.objects.none(), required=False, empty_label="Ninguno"
    )
    vence = forms.DateField(label="Vence", required=False, widget=forms.DateInput(attrs={"type": "date"}))
    descripcion = forms.CharField(label="Descripción", max_length=255, required=False)

    def __init__(self, *args, tipos=None, **kwargs):
        super().__init__(*args, **kwargs)
        if tipos is not None:
            self.fields["tipo"].queryset = tipos


class ReemplazarForm(forms.Form):
    archivo = forms.FileField(label="Nueva versión")
    vence = forms.DateField(label="Vence", required=False, widget=forms.DateInput(attrs={"type": "date"}))
