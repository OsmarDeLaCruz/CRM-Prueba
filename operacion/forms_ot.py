"""Formularios de las órdenes de trabajo: cabecera, equipo, material, bitácora, terminar y cancelar."""

from django import forms
from django.contrib.auth import get_user_model
from djangom.catalogo.models import Producto
from djangom.contactos.models import Contacto

from nucleo.models import RazonSocial
from nucleo.roles import NOMBRES

from .models import EquipoOT, OrdenTrabajo

# «Asignada a»: solo gente activa del taller, Dirección o Administración, con nombre (defecto 3 del original).
ROLES_OPERATIVOS = ("taller", "direccion", "administracion")
FECHA = forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")


def operativos():
    return (
        get_user_model().objects.filter(is_active=True, groups__name__in=[NOMBRES[r] for r in ROLES_OPERATIVOS])
        .exclude(first_name="").distinct().order_by("first_name", "last_name")
    )  # fmt: skip


class Usuario(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        return obj.get_full_name() or obj.get_username()


class CabeceraForm(forms.ModelForm):
    razon_social = forms.ModelChoiceField(
        RazonSocial.objects.none(), label="Razón social", error_messages={"required": "Elige la razón social."}
    )
    asignado_a = Usuario(None, label="Asignada a", required=False, empty_label="Sin asignar")

    class Meta:
        model = OrdenTrabajo
        fields = ["razon_social", "cliente", "oc_cliente", "referencia", "tipo", "prioridad", "fecha", "fecha_compromiso",
                  "asignado_a", "descripcion", "observaciones"]  # fmt: skip
        widgets = {"fecha": FECHA, "fecha_compromiso": FECHA, "descripcion": forms.Textarea(attrs={"rows": 3}),
                   "observaciones": forms.Textarea(attrs={"rows": 2})}  # fmt: skip
        error_messages = {"cliente": {"required": "Elige el cliente: sin él no hay remisión ni acta."},
                          "descripcion": {"required": "Captura el trabajo solicitado."}}  # fmt: skip

    def __init__(self, *args, nueva=True, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["cliente"].queryset = Contacto.objects.filter(es_cliente=True, activo=True).order_by("nombre")
        self.fields["cliente"].required = True
        self.fields["cliente"].empty_label = "Elige el cliente"
        self.fields["asignado_a"].queryset = operativos()
        if nueva:
            self.fields["razon_social"].queryset = RazonSocial.objects.activas()
        else:
            del self.fields["razon_social"]

    def datos(self) -> dict:
        return {k: v for k, v in self.cleaned_data.items() if k != "razon_social"}


MEDIDAS = [f"{p}_{m}" for p in ("dim_bomba", "dim_motor") for m in ("largo", "ancho", "alto", "flecha")] + [
    f"base_{n}_{m}" for n in (1, 2) for m in ("largo", "ancho", "alto", "material")
]
FILAS_MEDIDAS = (("Bomba", "dim_bomba", "flecha"), ("Motor", "dim_motor", "flecha"),
                 ("Base 1", "base_1", "material"), ("Base 2", "base_2", "material"))  # fmt: skip
CAMPOS_TEXTO = ["bomba", "recorte", "motor", "sello", "cople", "base", "guarda", "color_pintura", "adicionales",
                "solera_calzas"]  # fmt: skip


CAMPOS_PIEZA = ["pieza", "material", "plano_medidas"]  # los de una OT por pieza (fabricación u otro servicio)


class EquipoForm(forms.ModelForm):
    """Un renglón de la OT. Lleva los campos de bomba y los de pieza: la plantilla pinta los del tipo de la OT
    (_equipo_campos.html, `por_pieza`) y, en el alta, ot.js cambia de grupo al cambiar el tipo."""

    class Meta:
        model = EquipoOT
        fields = ["cantidad", "es_reparacion", *CAMPOS_PIEZA, *CAMPOS_TEXTO, "trabajos_especiales", "observaciones",
                  *MEDIDAS]  # fmt: skip
        widgets = {"trabajos_especiales": forms.Textarea(attrs={"rows": 2}),
                   "observaciones": forms.Textarea(attrs={"rows": 2}),
                   "plano_medidas": forms.Textarea(attrs={"rows": 2})}  # fmt: skip

    def __init__(self, *args, por_pieza: bool | None = None, **kwargs):
        """`por_pieza` True o False deja solo los campos de ese tipo de renglón (en una OT ya creada, guardar una pieza
        no toca los datos de bomba ni al revés); None, todos (el alta, donde el tipo aún cambia)."""
        super().__init__(*args, **kwargs)
        if por_pieza is True:
            for nombre in ["es_reparacion", *CAMPOS_TEXTO, "trabajos_especiales", *MEDIDAS]:
                del self.fields[nombre]
        elif por_pieza is False:
            for nombre in CAMPOS_PIEZA:
                del self.fields[nombre]
        self.fields["cantidad"].widget.attrs["min"] = 1
        for nombre in MEDIDAS:
            if nombre in self.fields and not nombre.endswith("material"):
                self.fields[nombre].widget.attrs.update(step="0.01", min="0")

    def medidas(self):
        """Filas de la matriz de dimensiones: (etiqueta, [campos largo, ancho, alto, flecha o material])."""
        return [(t, [self[f"{p}_{m}"] for m in ("largo", "ancho", "alto", ultimo)]) for t, p, ultimo in FILAS_MEDIDAS]


EquiposFormSet = forms.formset_factory(EquipoForm, extra=0, min_num=1, validate_min=True)


class MaterialForm(forms.Form):
    producto = forms.ModelChoiceField(
        Producto.objects.filter(activo=True).order_by("codigo"), required=False, label="Producto del catálogo",
        empty_label="Material libre (sin producto)",
    )  # fmt: skip
    descripcion = forms.CharField(label="Descripción", max_length=300, required=False,
                                  help_text="Para material libre, o para precisar el producto.")
    cantidad = forms.DecimalField(label="Cantidad", min_value=0.0001, max_digits=14, decimal_places=4, initial=1)
    equipo = forms.ModelChoiceField(EquipoOT.objects.none(), required=False, label="Equipo", empty_label="De la OT")
    solicitado_almacen = forms.BooleanField(label="Pedirlo al almacén", required=False)

    def __init__(self, *args, ot=None, **kwargs):
        super().__init__(*args, **kwargs)
        if ot is not None:
            self.fields["equipo"].queryset = ot.equipos.all()
            self.fields["equipo"].label = ot.nombre_renglon
            self.fields["equipo"].label_from_instance = lambda e: f"{ot.nombre_renglon} {e.orden}"
        self.fields["producto"].label_from_instance = lambda p: f"{p.codigo} · {p.nombre}"

    def clean(self):
        datos = super().clean()
        if not datos.get("producto") and not (datos.get("descripcion") or "").strip():
            self.add_error("descripcion", "Elige el producto o describe el material.")
        return datos


class NotaForm(forms.Form):
    texto = forms.CharField(label="Nota de avance", max_length=2000, widget=forms.Textarea(attrs={"rows": 2}))


class FotoForm(forms.Form):
    foto = forms.ImageField(label="Foto", widget=forms.ClearableFileInput(attrs={"accept": "image/*",
                                                                                  "capture": "environment"}))
    descripcion = forms.CharField(label="Descripción", max_length=255, required=False)


class MotivoForm(forms.Form):
    motivo = forms.CharField(label="Motivo", max_length=1000, widget=forms.Textarea(attrs={"rows": 3}),
                             error_messages={"required": "Escribe el motivo de la cancelación."})


def series_de(post, equipos) -> dict[int, list[str]]:
    """{equipo_pk: [series]} desde los campos `series_<pk>` («SN-1, SN-2»)."""
    return {e.pk: [s.strip() for s in post.get(f"series_{e.pk}", "").split(",") if s.strip()] for e in equipos}
