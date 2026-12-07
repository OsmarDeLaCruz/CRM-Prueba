"""Formularios de levantamientos (interno y enlace público), archivos y portal de clientes."""

from django import forms
from djangom.catalogo.models import Producto
from djangom.contactos.models import Contacto, PersonaDeContacto

from nucleo.models import RazonSocial

from .models import Levantamiento, PrioridadVisita, TipoVisita

CARACTERISTICAS = [("sanitario", "Sanitario"), ("corrosivo", "Corrosivo"), ("abrasivo", "Abrasivo"),
                   ("inflamable", "Inflamable"), ("toxico", "Tóxico"), ("sensible_cizalla", "Sensible a la cizalla")]
NORMAS = [("FDA", "FDA"), ("3-A", "3-A"), ("CIP", "CIP"), ("SIP", "SIP")]
PROBLEMAS = [("bajo_flujo", "Bajo flujo"), ("baja_presion", "Baja presión"), ("fugas", "Fugas"),
             ("cavitacion", "Cavitación"), ("taponamiento", "Taponamiento"), ("textura", "Cambio de textura"),
             ("alto_consumo", "Alto consumo eléctrico")]  # fmt: skip
MULTIPLES = {"caracteristicas": CARACTERISTICAS, "normas_sanitarias": NORMAS, "problemas_actuales": PROBLEMAS}

# (clave, título, campos). La 0 lleva cliente y contacto solo en el interno; la 6 nunca sale al público.
SECCIONES = (
    ("generales", "0. Datos generales", ("cliente", "persona", "planta", "tipo_solicitud", "informacion_pendiente")),
    ("proceso", "1. Proceso y operación", (
        "aplicacion", "flujo_valor", "flujo_unidad", "flujo_min", "flujo_max", "presion_descarga_valor",
        "presion_unidad", "recorrido_horizontal", "altura_vertical", "distancia_tanque", "tuberia_succion",
        "tuberia_descarga", "accesorios_succion", "accesorios_descarga", "tipo_operacion", "horas_dia")),
    ("fluido", "2. Fluido", (
        "fluido", "temperatura_normal", "temperatura_min", "temperatura_max", "densidad", "viscosidad",
        "consistencia", "contiene_solidos", "solidos_detalle", "caracteristicas")),
    ("instalacion", "3. Instalación y materiales", (
        "tipo_succion", "ambiente", "ciudad_altitud", "material_requerido", "aplicacion_sanitaria",
        "normas_sanitarias", "voltaje", "fases", "hz", "requiere_vfd")),
    ("evaluacion", "4. Evaluación integral", (
        "control_temperatura", "tipo_intercambiador", "requiere_homogenizacion", "equipo_actual_presion",
        "problemas_actuales")),
    ("reemplazo", "5. Equipo a reemplazar", (
        "reemplazo_marca", "reemplazo_modelo", "reemplazo_numero_serie", "reemplazo_hp_kw", "reemplazo_rpm",
        "reemplazo_voltaje", "reemplazo_problema_actual", "tiene_fotos_placa")),
    ("interno", "6. Uso interno COEBSA", Levantamiento.CAMPOS_INTERNOS),
)  # fmt: skip
SOLO_INTERNO = {"cliente", "persona", "informacion_pendiente", *Levantamiento.CAMPOS_INTERNOS}
COMPLETOS = {"informacion_pendiente", "reemplazo_problema_actual", "observaciones_tecnicas"}
CAMPOS_INTERNO = [c for _, _, campos in SECCIONES for c in campos]
CAMPOS_PUBLICO = [c for c in CAMPOS_INTERNO if c not in SOLO_INTERNO]


VACIO = "Elige una opción"


def opcion_vacia_en_espanol(form) -> None:
    """Django 6.1 pone «- Select an option -» en la opción vacía y aún no tiene traducción."""
    for campo in form.fields.values():
        if isinstance(campo, forms.ModelChoiceField):
            if campo.empty_label is not None:
                campo.empty_label = VACIO
        elif isinstance(campo, forms.ChoiceField) and not isinstance(campo, forms.MultipleChoiceField):
            campo.choices = [(v, VACIO if v == "" else e) for v, e in campo.choices]


def clientes():
    return Contacto.objects.filter(es_cliente=True, activo=True).order_by("nombre")


class _Base(forms.ModelForm):
    secciones_visibles = SECCIONES

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for nombre, opciones in MULTIPLES.items():
            if nombre in self.fields:
                campo = self.fields[nombre]
                self.fields[nombre] = forms.MultipleChoiceField(
                    label=campo.label, choices=opciones, required=False, widget=forms.CheckboxSelectMultiple)
        for nombre in COMPLETOS & set(self.fields):
            self.fields[nombre].widget.attrs["rows"] = 3
        opcion_vacia_en_espanol(self)

    def clean(self):
        datos = super().clean()
        for nombre in MULTIPLES:
            if nombre in self.fields:
                datos[nombre] = list(datos.get(nombre) or [])
        return datos

    def secciones(self):
        """[(clave, título, [campos ligados], ancho completo)] para la plantilla."""
        return [(clave, titulo, [(self[c], c in COMPLETOS or c in MULTIPLES) for c in campos if c in self.fields])
                for clave, titulo, campos in self.secciones_visibles
                if any(c in self.fields for c in campos)]  # fmt: skip


class LevantamientoForm(_Base):
    class Meta:
        model = Levantamiento
        fields = CAMPOS_INTERNO

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["cliente"].queryset = clientes()
        cliente = self.instance.cliente_id
        self.fields["persona"].queryset = PersonaDeContacto.objects.filter(contacto_id=cliente) if cliente else (
            PersonaDeContacto.objects.none())
        self.fields["persona"].help_text = "" if cliente else "Elige el cliente y guarda para ver sus contactos."
        opcion_vacia_en_espanol(self)

    def clean(self):
        datos = super().clean()
        if datos.get("persona") and datos["persona"].contacto_id != getattr(datos.get("cliente"), "pk", None):
            self.add_error("persona", "Ese contacto no es del cliente elegido.")
        return datos


class PublicoForm(_Base):
    """Lo que el cliente llena por el enlace: nunca cliente, contacto ni la sección interna."""

    class Meta:
        model = Levantamiento
        fields = CAMPOS_PUBLICO


class NuevoLevantamientoForm(forms.ModelForm):
    """Alta mínima: se crea al guardar (el original creaba uno vacío al entrar)."""

    razon_social = forms.ModelChoiceField(RazonSocial.objects.none(), label="Razón social")

    class Meta:
        model = Levantamiento
        fields = ["razon_social", "cliente", "planta", "tipo_solicitud", "aplicacion"]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["razon_social"].queryset = RazonSocial.objects.activas()
        self.fields["cliente"].queryset = clientes()
        opcion_vacia_en_espanol(self)


class VariosArchivos(forms.ClearableFileInput):
    allow_multiple_selected = True


class ArchivosField(forms.FileField):
    def __init__(self, *args, **kwargs):
        kwargs.setdefault("widget", VariosArchivos(attrs={"accept": ".jpg,.jpeg,.png,.webp,.heic,.pdf"}))
        super().__init__(*args, **kwargs)

    def clean(self, data, initial=None):
        lista = data if isinstance(data, list | tuple) else [data]
        return [super(ArchivosField, self).clean(d, initial) for d in lista if d]


class ArchivosForm(forms.Form):
    tipo = forms.ModelChoiceField(queryset=None, label="Tipo de archivo")
    archivos = ArchivosField(label="Fotos o croquis", help_text="JPG, PNG, WEBP, HEIC o PDF.")

    def __init__(self, *args, tipos, maximo: int, max_mb: int, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["tipo"].queryset = tipos
        self.maximo, self.max_mb = maximo, max_mb
        opcion_vacia_en_espanol(self)
        self.fields["archivos"].help_text = f"JPG, PNG, WEBP, HEIC o PDF; hasta {maximo} a la vez y {max_mb} MB cada uno."

    def clean_archivos(self):
        archivos = self.cleaned_data["archivos"]
        if not archivos:
            raise forms.ValidationError("Elige al menos un archivo.")
        if len(archivos) > self.maximo:
            raise forms.ValidationError(f"Sube a lo más {self.maximo} archivos a la vez.")
        for a in archivos:
            if a.size > self.max_mb * 1024 * 1024:
                raise forms.ValidationError(f"«{a.name}» pesa más de {self.max_mb} MB.")
        return archivos


# Portal


class CuentaPortalForm(forms.Form):
    nombre = forms.CharField(max_length=150)
    apellidos = forms.CharField(max_length=150, required=False)
    correo = forms.EmailField()


class PiezaPortalForm(forms.Form):
    producto = forms.ModelChoiceField(Producto.objects.filter(activo=True).order_by("codigo"), empty_label=VACIO)
    alias_cliente = forms.CharField(label="Alias del cliente", max_length=160, required=False)
    equipo_relacionado = forms.CharField(label="Equipo relacionado", max_length=160, required=False)
    consumo_estimado_mensual = forms.DecimalField(label="Consumo mensual estimado", required=False, min_value=0,
                                                  max_digits=14, decimal_places=4)  # fmt: skip


class VisitaPortalForm(forms.Form):
    """Lo que el cliente llena para pedir una visita; las reglas (fecha si es programada, algún medio de contacto)
    las aplica visitas_portal.solicitar_visita, que es la frontera."""

    tipo_visita = forms.ChoiceField(label="Tipo de visita", choices=[("", VACIO), *TipoVisita.choices])
    prioridad = forms.ChoiceField(label="Prioridad", choices=PrioridadVisita.choices, initial=PrioridadVisita.PROGRAMADA,
                                  widget=forms.RadioSelect)  # fmt: skip
    fecha_preferida = forms.DateField(label="Fecha preferida (si es programada)", required=False,
                                      widget=forms.DateInput(attrs={"type": "date"}, format="%Y-%m-%d"))  # fmt: skip
    mensaje = forms.CharField(label="Descripción", max_length=2000, widget=forms.Textarea(attrs={"rows": 4}))
    contacto_nombre = forms.CharField(label="Persona de contacto", max_length=120, required=False)
    contacto_telefono = forms.CharField(label="Teléfono", max_length=40, required=False,
                                        widget=forms.TextInput(attrs={"inputmode": "tel", "autocomplete": "tel"}))  # fmt: skip
    contacto_correo = forms.EmailField(label="Correo", required=False)
