from django import forms
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import UploadedFile
from djangom import permisos

from .fotos import ligera
from .models import (
    Familia,
    Parametros,
    RazonSocial,
    TerminosCondiciones,
    UmbralMarca,
    clave_marca,
    prefijo_valido,
)

LOGO_MAX_MB = 10


class RazonSocialForm(forms.ModelForm):
    class Meta:
        model = RazonSocial
        fields = [
            "nombre", "nombre_corto", "rfc", "regimen_fiscal", "direccion", "codigo_postal", "telefono", "correo",
            "sitio", "gerente", "logo", "prefijo_folios", "color_primario", "activo",
        ]
        widgets = {"direccion": forms.Textarea(attrs={"rows": 3}), "logo": forms.ClearableFileInput(
            attrs={"accept": "image/png,image/jpeg,image/webp"}),
            "color_primario": forms.TextInput(attrs={
                "placeholder": "#1D4ED8", "maxlength": 7, "pattern": "#[0-9a-fA-F]{6}", "autocomplete": "off",
                "spellcheck": "false", "data-co-color-hex": ""})}
        help_texts = {"color_primario": "Color de la marca; se usa en botones, menú y PDF."}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["gerente"].queryset = get_user_model().objects.filter(is_active=True).order_by(
            "first_name", "last_name", "username")
        self.fields["gerente"].empty_label = "Sin gerente"
        self.fields["gerente"].label_from_instance = lambda u: u.get_full_name() or u.get_username()

    def clean_prefijo_folios(self):
        prefijo = self.cleaned_data["prefijo_folios"].strip().upper()
        prefijo_valido(prefijo)
        return prefijo

    def clean_color_primario(self):
        return self.cleaned_data["color_primario"].strip().upper()

    def clean_rfc(self):
        return self.cleaned_data["rfc"].strip().upper()

    def clean_logo(self):
        """Se acepta un archivo pesado (los logos de imprenta, en CMYK y de miles de píxeles, pasan de 2 MB) y se guarda
        ligero: en RGB y de 1200 px a lo más (nucleo.fotos.ligera)."""
        logo = self.cleaned_data.get("logo")
        if not isinstance(logo, UploadedFile):  # sin cambio o «Borrar»
            return logo
        if logo.size > LOGO_MAX_MB * 1024 * 1024:
            raise forms.ValidationError(f"El logo pesa más de {LOGO_MAX_MB} MB; súbelo más ligero.")
        return ligera(logo)


class ParametrosForm(forms.ModelForm):
    class Meta:
        model = Parametros
        fields = ["iva_tasa", "tc_usd", "tc_eur", "umbral_forecast", "vigencia_cotizacion_dias", "dias_credito",
                  "moneda"]


class BaseUmbralesMarca(forms.BaseModelFormSet):
    def add_fields(self, form, index):
        super().add_fields(form, index)
        if "DELETE" in form.fields:
            form.fields["DELETE"].label = "Quitar"

    def clean(self):
        """La restricción única no ve dos filas nuevas del mismo envío («Grundfos» y «grundfos»)."""
        super().clean()
        vistas = set()
        for form in self.forms:
            if not getattr(form, "cleaned_data", None) or form.cleaned_data.get("DELETE"):
                continue
            clave = clave_marca(form.cleaned_data.get("marca", ""))
            if clave in vistas:
                form.add_error("marca", "Esa marca ya tiene umbral.")
            vistas.add(clave)


UmbralesMarcaFormSet = forms.modelformset_factory(
    UmbralMarca, fields=["marca", "umbral"], formset=BaseUmbralesMarca, extra=2, can_delete=True,
)


class TerminosForm(forms.ModelForm):
    class Meta:
        model = TerminosCondiciones
        fields = ["nombre", "razon_social", "texto", "por_defecto", "activo"]
        widgets = {"texto": forms.Textarea(attrs={"rows": 12})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["razon_social"].queryset = RazonSocial.objects.activas()
        self.fields["razon_social"].empty_label = "Todas las razones sociales"


class UsuarioForm(forms.Form):
    nombre = forms.CharField(max_length=150)
    apellidos = forms.CharField(max_length=150, required=False)
    correo = forms.EmailField(help_text="Con él entra al sistema.")
    telefono = forms.CharField(label="Teléfono", max_length=40, required=False,
                               widget=forms.TextInput(attrs={"type": "tel", "inputmode": "tel"}))  # fmt: skip
    rol = forms.ChoiceField()
    razones = forms.ModelMultipleChoiceField(
        label="Empresas asignadas", queryset=RazonSocial.objects.none(), required=False,
        widget=forms.CheckboxSelectMultiple(attrs={"class": "co-interruptor"}),
        help_text="Solo verá y elegirá estas en el selector de empresa. Sin marcar ninguna, trabaja con todas.",
    )  # fmt: skip
    # El rol que la persona vio al abrir el formulario: si cambió al enviar, alguien más lo cambió y no se pisa.
    rol_visto = forms.CharField(required=False, widget=forms.HiddenInput)

    def __init__(self, *args, usuario=None, por=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.usuario = usuario
        opciones = permisos.opciones_de_rol()
        if por is not None and not permisos.es_admin(por):
            # Dar el rol Dirección es dar control total: solo un administrador lo asigna.
            from .roles import ROLES_DE_ADMINISTRADOR

            opciones = [(clave, texto) for clave, texto in opciones if clave not in ROLES_DE_ADMINISTRADOR]
        self.fields["rol"].choices = opciones
        self.fields["razones"].queryset = RazonSocial.objects.activas()

    def clean_correo(self):
        correo = self.cleaned_data["correo"].strip().lower()
        otros = get_user_model().objects.filter(username__iexact=correo)
        if self.usuario is not None:
            otros = otros.exclude(pk=self.usuario.pk)
        if otros.exists():
            raise forms.ValidationError("Ya hay una cuenta con ese correo.")
        return correo


def _singular(nombre: str) -> str:
    """Nombre sin mayúsculas ni plural sencillo (-s, -es), para no repetir «Servicio» y «Servicios»."""
    n = " ".join(nombre.casefold().split())
    return n[:-2] if n.endswith("es") and len(n) > 4 else n[:-1] if n.endswith("s") and len(n) > 3 else n


class FamiliaForm(forms.ModelForm):
    class Meta:
        model = Familia
        fields = ["nombre", "activa"]

    def clean_nombre(self):
        nombre = " ".join(self.cleaned_data["nombre"].split())
        otras = Familia.objects.all()
        if self.instance.pk:
            otras = otras.exclude(pk=self.instance.pk)
        # «Servicio» y «Servicios» son la misma familia: se compara sin el plural.
        if any(_singular(o.nombre) == _singular(nombre) for o in otras):
            raise forms.ValidationError(f"Ya existe la familia «{nombre}» (o una igual en plural o singular).")
        return nombre
