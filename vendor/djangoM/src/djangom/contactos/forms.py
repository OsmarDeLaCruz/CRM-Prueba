"""Formularios de contactos: alta y edición con aviso de posibles duplicados, dirección y persona de contacto."""

from django import forms
from django.contrib.auth import get_user_model
from django.db.models import Q

from djangom import permisos
from djangom.sat import RegimenFiscal, UsoCFDI, normalizar_rfc

from .duplicados import MISMO_RFC, posibles_duplicados
from .models import Contacto, Direccion, Estado, Etiqueta, PersonaDeContacto
from .servicios import CAMPOS, CAMPOS_DIRECCION, CAMPOS_PERSONA

# Duplicados que se listan en el aviso (el resto se resume en «y N más»), como en cimejal.
DUPLICADOS_VISIBLES = 5
# Si cambia alguno de estos en una edición, se vuelve a buscar duplicados.
CAMPOS_DE_IDENTIDAD = ("nombre", "nombre_comercial", "razon_social", "telefono", "correo")


def duplicados_para_aviso(datos, *, excluir, usuario) -> list:
    """Los posibles duplicados que frenan el alta o la edición hasta confirmar «es otro» (el formulario y la acción
    contactos.crear / contactos.actualizar). El RFC repetido no cuenta: ya tiene su error en el campo."""
    return [d for d in posibles_duplicados(datos, excluir=excluir, usuario=usuario) if MISMO_RFC not in d.motivos]


def aviso_de_duplicados(n: int) -> str:
    return "Ya hay un contacto que se parece a este." if n == 1 else f"Ya hay {n} contactos que se parecen a este."


def responsables_elegibles(actual_id=None):
    """Usuarios a los que se puede asignar un contacto: los activos y, al editar, quien ya era responsable aunque se
    haya dado de baja (cimejal, EmpresaForm: guardar no le quita el contacto)."""
    filtro = (Q(is_active=True) | Q(pk=actual_id)) if actual_id else Q(is_active=True)
    return get_user_model().objects.filter(filtro).order_by("first_name", "last_name", "username")


def nombre_de_usuario(usuario) -> str:
    return usuario.get_full_name() or usuario.get_username()


class ResponsableField(forms.ModelChoiceField):
    def label_from_instance(self, obj) -> str:
        return nombre_de_usuario(obj)


class ContactoForm(forms.ModelForm):
    """Alta y edición. Antes de guardar avisa de contactos parecidos (`duplicados`) entre los que el usuario ve; con
    el botón «Es otro, guardar» (`es_otro=1`) se guarda de todos modos. Ese botón va después de «Guardar»: Enter usa
    el primer botón del formulario y no debe confirmar el duplicado (Creativo). Un RFC repetido no se puede confirmar:
    es único (`rfc_existente` dice cuál es, si el usuario lo ve)."""

    responsable = ResponsableField(
        queryset=get_user_model().objects.none(), required=False, empty_label="Sin responsable"
    )
    etiquetas = forms.ModelMultipleChoiceField(
        queryset=Etiqueta.objects.all(), required=False, widget=forms.CheckboxSelectMultiple
    )
    etiquetas_nuevas = forms.CharField(
        label="Etiquetas nuevas", required=False, max_length=300, help_text="Separadas por coma."
    )
    es_otro = forms.BooleanField(required=False, widget=forms.HiddenInput)
    # Más largos que en el modelo: se escriben con espacios, guiones o paréntesis y el modelo los normaliza.
    rfc = forms.CharField(
        label="RFC", required=False, max_length=20,
        widget=forms.TextInput(attrs={"autocapitalize": "characters", "spellcheck": "false"}),
    )  # fmt: skip
    telefono = forms.CharField(
        label="Teléfono", required=False, max_length=40,
        widget=forms.TextInput(attrs={"type": "tel", "autocomplete": "tel", "inputmode": "tel"}),
    )  # fmt: skip

    class Meta:
        model = Contacto
        fields = [*CAMPOS, "etiquetas"]
        widgets = {
            "tipo": forms.RadioSelect,
            "notas": forms.Textarea(attrs={"rows": 3}),
            "correo": forms.EmailInput(attrs={"autocomplete": "email"}),
            "cp_fiscal": forms.TextInput(attrs={"inputmode": "numeric", "maxlength": 5}),
        }

    def __init__(self, *args, usuario=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.usuario = usuario
        self.alta = self.instance.pk is None
        self.duplicados = []
        self.fields["responsable"].queryset = responsables_elegibles(self.instance.responsable_id)
        self.fields["regimen_fiscal"].choices = [("", "Sin régimen")] + [
            (r.value, f"{r.value} · {r.label}") for r in RegimenFiscal
        ]
        self.fields["uso_cfdi"].choices = [("", "Sin definir")] + [(u.value, f"{u.value} · {u.label}") for u in UsoCFDI]
        if not self.alta and self.instance.telefono and not self.is_bound:
            self.initial["telefono"] = self.instance.telefono_legible

    def clean_etiquetas_nuevas(self) -> list[str]:
        texto = self.cleaned_data.get("etiquetas_nuevas") or ""
        return [n for n in (" ".join(p.split()) for p in texto.split(",")) if n]

    def clean(self):
        datos = super().clean()
        cambio = self.alta or set(CAMPOS_DE_IDENTIDAD) & set(self.changed_data)
        if cambio and not datos.get("es_otro") and (datos.get("nombre") or "").strip():
            self.duplicados = duplicados_para_aviso(datos, excluir=self.instance.pk, usuario=self.usuario)
            if self.duplicados:
                raise forms.ValidationError(aviso_de_duplicados(len(self.duplicados)), code="duplicado")
        return datos

    @property
    def duplicados_visibles(self):
        return self.duplicados[:DUPLICADOS_VISIBLES]

    @property
    def duplicados_de_mas(self) -> int:
        return max(0, len(self.duplicados) - DUPLICADOS_VISIBLES)

    @property
    def rfc_repetido(self) -> bool:
        return self.is_bound and self.has_error("rfc", "rfc_duplicado")

    @property
    def rfc_existente(self):
        """El contacto que ya tiene el RFC escrito, si el usuario lo ve (para enlazarlo); si no, None."""
        if not self.rfc_repetido:
            return None
        rfc = normalizar_rfc(self.data.get(self.add_prefix("rfc")))
        consulta = Contacto.objects.all() if self.usuario is None else permisos.visibles(self.usuario, Contacto)
        return consulta.filter(rfc=rfc).exclude(pk=self.instance.pk).first()

    def datos(self) -> dict:
        """Lo que se pasa a servicios.crear / servicios.actualizar."""
        return {campo: self.cleaned_data.get(campo) for campo in CAMPOS}

    def etiquetas_elegidas(self) -> list:
        return [*self.cleaned_data.get("etiquetas", []), *self.cleaned_data.get("etiquetas_nuevas", [])]


class DireccionForm(forms.ModelForm):
    prefijo = "dir"

    class Meta:
        model = Direccion
        fields = list(CAMPOS_DIRECCION)
        widgets = {"cp": forms.TextInput(attrs={"inputmode": "numeric", "autocomplete": "postal-code"})}

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("prefix", self.prefijo)
        super().__init__(*args, **kwargs)
        self.fields["estado"].choices = [("", "Elige un estado"), *Estado.choices]


class PersonaForm(forms.ModelForm):
    prefijo = "per"
    telefono = forms.CharField(
        label="Teléfono",
        required=False,
        max_length=40,
        widget=forms.TextInput(attrs={"type": "tel", "inputmode": "tel"}),
    )

    class Meta:
        model = PersonaDeContacto
        fields = list(CAMPOS_PERSONA)

    def __init__(self, *args, **kwargs):
        kwargs.setdefault("prefix", self.prefijo)
        super().__init__(*args, **kwargs)
