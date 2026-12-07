"""Formularios del acta de equipo: ficha, servicio, firma, archivo y revisión nueva."""

import base64
import binascii

from django import forms
from djangom.contactos.models import Contacto

from .models import COMPONENTES_SERIE, Equipo, SerieEquipo, ServicioEquipo
from .servicios_equipos import ALCANCES, CAMPOS_ACTA, CARACTERISTICAS

FECHA = forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d")

# Secciones del acta en el orden del original: (título, campos).
SECCIONES = (
    ("Datos generales", ("cliente", "fecha", "planta_area", "proyecto_aplicacion", "oc_cliente", "factura",
                         "fecha_entrega", "cantidad_equipos")),
    ("Equipo suministrado", ("marca", "modelo", "tipo_bomba", "tipo_bomba_otra", "conexiones", "material_cuerpo",
                             "elastomeros", "tipo_sello", "material_sello", "motor_hp_kw", "motor_rpm",
                             "motor_voltaje", "motor_frame", "incluye_vfd", "vfd_marca_modelo")),
    # Las series van en su propia tabla, una fila por pieza (SeriesFormSet, en esta misma sección).
    ("Identificadores", ("ubicacion_en_cliente",)),
    ("Condiciones de operación declaradas", ("fluido_declarado", "temperatura_operacion", "flujo_considerado",
                                             "presion_considerada", "viscosidad_considerada", "densidad_gravedad",
                                             "contenido_solidos", "solidos_detalle", "caracteristicas_especiales")),
    ("Alcance del suministro", ("alcance_suministro", "accesorios_comentarios")),
    ("Configuración final", ("tiene_base", "base_tipo_material", "tiene_cople", "cople_tipo", "tiene_guarda",
                             "guarda_material", "color_pintura", "recorte_impulsor_aplica",
                             "recorte_impulsor_detalle", "modificaciones_especiales", "alineacion_ensamble_revisado",
                             "alineacion_observaciones", "prueba_revision_realizada", "prueba_observaciones")),
    ("Validación interna", ("equipo_revisado_fisicamente", "datos_placa_capturados", "sello_elastomeros_confirmados",
                            "motor_voltaje_confirmados", "base_cople_guarda_confirmados", "fotos_cargadas",
                            "remision_generada", "configuracion_final_registrada", "listo_para_entrega",
                            "observaciones_internas")),
    ("Conformidad", ("estado_recepcion", "observaciones_cliente")),
)  # fmt: skip
ETIQUETAS = {
    "equipo_revisado_fisicamente": "Equipo revisado físicamente", "datos_placa_capturados": "Datos de placa capturados",
    "sello_elastomeros_confirmados": "Sello y elastómeros confirmados",
    "motor_voltaje_confirmados": "Motor y voltaje confirmados",
    "base_cople_guarda_confirmados": "Base, cople y guarda confirmados", "fotos_cargadas": "Fotos cargadas",
    "remision_generada": "Remisión generada", "configuracion_final_registrada": "Configuración final registrada",
    "listo_para_entrega": "Listo para entrega", "ubicacion_en_cliente": "Ubicación en planta",
}  # fmt: skip
AYUDAS = {"material_sello": "Silicio, carbón, cerámico u otros.", "viscosidad_considerada": "cP, cSt o SSU.",
          "tipo_bomba_otra": "Solo si el tipo es «Otra»."}  # fmt: skip
LARGOS = {"accesorios_comentarios", "modificaciones_especiales", "alineacion_observaciones", "prueba_observaciones",
          "observaciones_internas", "observaciones_cliente", "caracteristicas_especiales", "alcance_suministro"}


class ActaForm(forms.ModelForm):
    caracteristicas_especiales = forms.MultipleChoiceField(
        label="Características especiales", choices=CARACTERISTICAS, required=False,
        widget=forms.CheckboxSelectMultiple,
    )  # fmt: skip
    alcance_suministro = forms.MultipleChoiceField(
        label="Alcance del suministro", choices=ALCANCES, required=False, widget=forms.CheckboxSelectMultiple
    )

    class Meta:
        model = Equipo
        fields = CAMPOS_ACTA
        widgets = {
            "fecha": FECHA, "fecha_entrega": FECHA,
            **{c: forms.Textarea(attrs={"rows": 2}) for c in LARGOS - {"caracteristicas_especiales",
                                                                       "alcance_suministro"}},
        }  # fmt: skip

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["cliente"].queryset = Contacto.objects.filter(es_cliente=True, activo=True).order_by("nombre")
        self.fields["cliente"].empty_label = "Elige el cliente"
        for nombre, campo in self.fields.items():
            if nombre in ETIQUETAS:
                campo.label = ETIQUETAS[nombre]
            elif campo.label:
                campo.label = campo.label[:1].upper() + campo.label[1:]
            if nombre in AYUDAS:
                campo.help_text = AYUDAS[nombre]

    def secciones(self):
        return [(titulo, [self[c] for c in campos]) for titulo, campos in SECCIONES]


class SerieForm(forms.ModelForm):
    class Meta:
        model = SerieEquipo
        fields = COMPONENTES_SERIE
        labels = {"bomba": "Bomba", "motor": "Motor", "reductor": "Reductor", "variador": "Variador"}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for campo in self.fields.values():
            campo.widget.attrs["autocomplete"] = "off"


SeriesBase = forms.formset_factory(SerieForm, extra=0)


def series_formset(acta=None, data=None, editable: bool = True):
    """Una fila por pieza: las capturadas y, para editar, vacías hasta la cantidad de equipos del acta y una más para
    agregar. `data` (POST) manda sobre lo guardado."""
    filas = [{c: getattr(s, c) for c in COMPONENTES_SERIE} for s in acta.series.all()] if acta and acta.pk else []
    piezas = max(len(filas), acta.cantidad_equipos if acta else 1, 1)
    inicial = filas + ([{} for _ in range(piezas - len(filas) + 1)] if editable else [])
    return SeriesBase(data, initial=inicial, prefix="series")


def filas_de(formset) -> list[dict]:
    return [f.cleaned_data for f in formset.forms if f.cleaned_data]


class ServicioForm(forms.ModelForm):
    class Meta:
        model = ServicioEquipo
        fields = ("fecha", "tipo", "tecnico", "descripcion")
        widgets = {"fecha": FECHA, "descripcion": forms.Textarea(attrs={
            "rows": 3, "placeholder": "Qué se hizo, refacciones usadas, observaciones"})}  # fmt: skip
        labels = {"fecha": "Fecha", "tipo": "Tipo", "tecnico": "Técnico", "descripcion": "Descripción"}
        error_messages = {"descripcion": {"required": "Captura qué se le hizo al equipo."}}


class FirmaForm(forms.Form):
    """La firma llega del lienzo como `data:image/png;base64,...`."""

    nombre = forms.CharField(label="Nombre", max_length=160)
    cargo = forms.CharField(label="Cargo", max_length=120, required=False)
    firma = forms.CharField(widget=forms.HiddenInput, required=False)

    def clean_firma(self):
        return png_de_data_url(self.cleaned_data.get("firma") or "")


def png_de_data_url(texto: str) -> bytes:
    prefijo = "data:image/png;base64,"
    if not texto:
        return b""
    if not texto.startswith(prefijo):
        raise forms.ValidationError("La firma no es una imagen válida.")
    try:
        return base64.b64decode(texto[len(prefijo):], validate=True)
    except (binascii.Error, ValueError) as error:
        raise forms.ValidationError("La firma no es una imagen válida.") from error


class ArchivoForm(forms.Form):
    tipo = forms.ModelChoiceField(label="Tipo de archivo", queryset=None, empty_label="Elige el tipo")
    archivo = forms.FileField(label="Archivo (imagen o PDF)")

    def __init__(self, *args, tipos=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["tipo"].queryset = tipos


class MotivoForm(forms.Form):
    motivo = forms.CharField(label="Motivo", widget=forms.Textarea(attrs={"rows": 2}), max_length=500)
