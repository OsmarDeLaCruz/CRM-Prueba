"""El formulario de referencia de una organización: las reglas viven en el modelo y las repite full_clean del servicio."""

import base64

from django import forms
from django.core.exceptions import ValidationError

from djangom.conf import ajuste

from .models import Organizacion

TIPOS_LOGO = {"image/png", "image/jpeg", "image/webp"}


class OrganizacionForm(forms.ModelForm):
    archivo_logo = forms.FileField(label="Logo", required=False, help_text="PNG, JPEG o WebP.")

    class Meta:
        model = Organizacion
        fields = ["nombre", "razon_social", "rfc", "regimen", "cp", "direccion", "telefono", "correo", "sitio", "leyenda",
                  "color", "prefijo_folios"]  # fmt: skip

    def clean_archivo_logo(self):
        archivo = self.cleaned_data.get("archivo_logo")
        if not archivo:
            return ""
        if archivo.content_type not in TIPOS_LOGO:
            raise ValidationError("El logo va en PNG, JPEG o WebP.")
        tope = ajuste("ORGANIZACION_LOGO_MAX_KB", 512)
        if archivo.size > tope * 1024:
            raise ValidationError(f"El logo pasa de {tope} KB.")
        return f"data:{archivo.content_type};base64,{base64.b64encode(archivo.read()).decode('ascii')}"

    def datos(self) -> dict:
        """Lo capturado para la acción: el logo solo si subieron uno, para no borrar el que ya tiene."""
        datos = {campo: self.cleaned_data[campo] for campo in self.Meta.fields}
        if self.cleaned_data.get("archivo_logo"):
            datos["logo"] = self.cleaned_data["archivo_logo"]
        return datos
