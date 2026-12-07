"""Formulario de un equipo de la base instalada del cliente: datos de placa, área y dos fotos validadas."""

from django import forms
from django.core.files.uploadedfile import UploadedFile

from nucleo.fotos import ACEPTA_HEIF, HEIF, a_jpeg

from .models import EquipoInstalado

MAX_MB = 8
# Lo que Pillow reconoce al abrir la imagen, no la extensión que diga el archivo. HEIC (iPhone) se guarda como JPEG.
FORMATOS = {"JPEG", "PNG", "WEBP", *HEIF}
ACEPTA = f"image/jpeg,image/png,image/webp,{ACEPTA_HEIF}"


class EquipoInstaladoForm(forms.ModelForm):
    class Meta:
        model = EquipoInstalado
        fields = ["marca", "modelo", "numero_serie", "area", "foto_placa", "foto_equipo", "notas"]
        widgets = {
            "notas": forms.Textarea(attrs={"rows": 3}),
            "foto_placa": forms.ClearableFileInput(attrs={"accept": ACEPTA}),
            "foto_equipo": forms.ClearableFileInput(attrs={"accept": ACEPTA}),
        }
        help_texts = {"foto_placa": f"JPG, PNG, WEBP o HEIC; hasta {MAX_MB} MB.",
                      "foto_equipo": f"JPG, PNG, WEBP o HEIC; hasta {MAX_MB} MB."}  # fmt: skip

    def _foto(self, campo):
        archivo = self.cleaned_data.get(campo)
        if isinstance(archivo, UploadedFile):
            if archivo.size > MAX_MB * 1024 * 1024:
                raise forms.ValidationError(f"La foto pesa más de {MAX_MB} MB.")
            imagen = getattr(archivo, "image", None)
            if imagen is None or imagen.format not in FORMATOS:
                raise forms.ValidationError("Sube la foto en JPG, PNG, WEBP o HEIC.")
            return a_jpeg(archivo)
        return archivo

    def clean_foto_placa(self):
        return self._foto("foto_placa")

    def clean_foto_equipo(self):
        return self._foto("foto_equipo")

    def clean(self):
        datos = super().clean()
        if not any((datos.get(c) or "").strip() for c in ("marca", "modelo", "numero_serie")):
            raise forms.ValidationError("Captura al menos la marca, el modelo o el número de serie.")
        return datos
