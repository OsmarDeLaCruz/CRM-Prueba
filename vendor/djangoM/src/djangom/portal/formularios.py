"""Formularios del portal. Topes en cada campo: es entrada anónima, y `max_length` en la contraseña evita gastar el hash
en un texto enorme."""

from django import forms


class EntrarForm(forms.Form):
    # Texto y no EmailField: un correo mal escrito recibe el mismo mensaje que una contraseña equivocada.
    correo = forms.CharField(max_length=254)
    contrasena = forms.CharField(max_length=4096, strip=False)


class RecuperarForm(forms.Form):
    correo = forms.CharField(max_length=254)


class ContrasenaForm(forms.Form):
    contrasena = forms.CharField(max_length=4096, strip=False)
    confirmar = forms.CharField(max_length=4096, strip=False)

    def clean(self):
        datos = super().clean()
        if datos.get("contrasena") != datos.get("confirmar"):
            raise forms.ValidationError("Las dos contraseñas no coinciden.")
        return datos


class SubirForm(forms.Form):
    tipo = forms.IntegerField(min_value=1)
    archivo = forms.FileField()


class SolicitudForm(forms.Form):
    asunto = forms.CharField(max_length=200)
    detalle = forms.CharField(max_length=5000, required=False)
