"""Formularios del CRM: alta y datos de la oportunidad, seguimiento, documentos, cotización ligada y el embudo."""

from django import forms
from django.utils import timezone
from djangom.actividades.models import tipos
from djangom.contactos.models import Contacto
from djangom.embudo.models import Etapa, MotivoPerdida, TipoEtapa, monedas

from nucleo.models import RazonSocial

from .models import CategoriaForecast, Cotizacion, Disponibilidad, ProximaAccion, ResultadoSeguimiento


class Fecha(forms.DateInput):
    input_type = "date"

    def __init__(self, attrs=None):
        super().__init__(attrs, format="%Y-%m-%d")


def etapas_abiertas():
    return Etapa.objects.filter(activa=True, tipo=TipoEtapa.ABIERTA).order_by("orden", "pk")


def opciones_proxima_accion(actual: str = "") -> list[tuple[str, str]]:
    """Las del catálogo activas. `actual`, lo que ya tiene la oportunidad (texto de antes del catálogo o una opción
    desactivada), sigue en la lista para que guardar otros datos no lo borre ni lo rechace."""
    nombres = list(ProximaAccion.objects.filter(activo=True).values_list("nombre", flat=True))
    if actual and actual not in nombres:
        nombres.append(actual)
    return [("", "Sin próxima acción"), *((n, n) for n in nombres)]


class NuevaOportunidadForm(forms.Form):
    razon_social = forms.ModelChoiceField(label="Razón social", queryset=RazonSocial.objects.none(), empty_label=None)
    # shortcut: un <select> con los clientes activos; con miles de clientes, pasar al Autocompletar de djangom.ui.
    contacto = forms.ModelChoiceField(label="Cliente", queryset=Contacto.objects.none(), empty_label="Elige un cliente")
    titulo = forms.CharField(label="Título", max_length=200,
                             widget=forms.TextInput(attrs={"placeholder": "Bomba centrífuga para planta 2"}))  # fmt: skip
    notas = forms.CharField(label="Descripción", required=False, widget=forms.Textarea(attrs={"rows": 3}))
    monto = forms.DecimalField(label="Monto estimado", min_value=0, decimal_places=2, initial=0)
    moneda = forms.ChoiceField(label="Moneda", choices=monedas, initial="MXN")
    etapa = forms.ModelChoiceField(label="Etapa", queryset=Etapa.objects.none(), empty_label=None)
    categoria_forecast = forms.ChoiceField(label="Categoría de forecast", choices=CategoriaForecast.choices,
                                           initial=CategoriaForecast.POTENCIAL)  # fmt: skip
    cierre_estimado = forms.DateField(label="Cierre estimado", required=False, widget=Fecha())

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["razon_social"].queryset = RazonSocial.objects.activas()
        self.fields["contacto"].queryset = Contacto.objects.filter(es_cliente=True, activo=True).order_by("nombre")
        self.fields["etapa"].queryset = etapas_abiertas()
        self.fields["cierre_estimado"].initial = timezone.localdate()


class DatosForm(forms.Form):
    titulo = forms.CharField(label="Título", max_length=200)
    monto = forms.DecimalField(label="Monto estimado", min_value=0, decimal_places=2)
    moneda = forms.ChoiceField(label="Moneda", choices=monedas)
    cierre_estimado = forms.DateField(label="Cierre estimado", required=False, widget=Fecha())
    probabilidad = forms.IntegerField(label="Probabilidad manual (%)", required=False, min_value=0, max_value=100,
                                      help_text="Vacía: la de la etapa.")  # fmt: skip
    categoria_forecast = forms.ChoiceField(label="Categoría de forecast", choices=CategoriaForecast.choices)
    disponibilidad = forms.ChoiceField(label="Disponibilidad", required=False,
                                       choices=[("", "Sin definir"), *Disponibilidad.choices])  # fmt: skip
    proxima_accion = forms.ChoiceField(label="Próxima acción", required=False)
    fecha_proxima_accion = forms.DateField(label="Fecha de la próxima acción", required=False, widget=Fecha())
    notas = forms.CharField(label="Descripción", required=False, widget=forms.Textarea(attrs={"rows": 3}))

    DE_OPORTUNIDAD = ("titulo", "monto", "moneda", "cierre_estimado", "probabilidad", "notas")
    DE_FICHA = ("categoria_forecast", "disponibilidad", "proxima_accion", "fecha_proxima_accion")

    def __init__(self, *args, accion_actual: str = "", **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["proxima_accion"].choices = opciones_proxima_accion(accion_actual)

    def clean(self):
        datos = super().clean()
        if bool(datos.get("proxima_accion")) != bool(datos.get("fecha_proxima_accion")):
            self.add_error("fecha_proxima_accion", "La próxima acción lleva texto y fecha.")
        return datos

    @classmethod
    def inicial(cls, o):
        ficha = o.ficha
        return {**{c: getattr(o, c) for c in cls.DE_OPORTUNIDAD}, **{c: getattr(ficha, c) for c in cls.DE_FICHA}}


class MoverForm(forms.Form):
    etapa = forms.ModelChoiceField(label="Etapa", queryset=Etapa.objects.none(), empty_label=None)

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["etapa"].queryset = etapas_abiertas()


class SeguimientoForm(forms.Form):
    prefix = "seg"
    tipo = forms.ChoiceField(label="Tipo", choices=tipos, initial="llamada")
    resultado = forms.ModelChoiceField(label="Resultado", queryset=ResultadoSeguimiento.objects.none(), required=False,
                                       empty_label="Sin resultado")  # fmt: skip
    descripcion = forms.CharField(label="Qué pasó", widget=forms.Textarea(attrs={"rows": 3}))
    proxima_accion = forms.ChoiceField(label="Próxima acción", required=False)
    fecha_proxima_accion = forms.DateField(label="Fecha", required=False, widget=Fecha())

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["resultado"].queryset = ResultadoSeguimiento.objects.filter(activo=True)
        self.fields["proxima_accion"].choices = opciones_proxima_accion()
        self.fields["fecha_proxima_accion"].widget.attrs["min"] = timezone.localdate().isoformat()


class AdjuntoForm(forms.Form):
    prefix = "doc"
    archivo = forms.FileField(label="Archivo")


class LigarForm(forms.Form):
    cotizacion = forms.ModelChoiceField(label="Cotización", queryset=Cotizacion.objects.none(),
                                        empty_label="Elige la cotización")  # fmt: skip

    def __init__(self, *args, oportunidad, cotizaciones, **kwargs):
        """`cotizaciones`: las que quien liga puede ver; el cliente ya no basta, porque dos vendedores comparten clientes."""
        super().__init__(*args, **kwargs)
        self.fields["cotizacion"].queryset = (
            cotizaciones.filter(venta__cliente_id=oportunidad.contacto_id)
            .exclude(estado="reemplazada")
            .order_by("-folio")
        )
        self.fields["cotizacion"].label_from_instance = lambda c: f"{c.folio} · {c.get_estado_display()}"


class EtapaForm(forms.ModelForm):
    class Meta:
        model = Etapa
        fields = ["nombre", "orden", "probabilidad", "tipo", "tono", "activa"]
        labels = {"probabilidad": "Probabilidad por defecto (%)", "tono": "Color"}
        help_texts = {"orden": "Vacío en una etapa nueva: va al final.",
                      "probabilidad": "La que toma una oportunidad al llegar a esta etapa. Una etapa ganada vale 100 y una perdida 0."}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["orden"].required = False


class ResultadoForm(forms.ModelForm):
    class Meta:
        model = ResultadoSeguimiento
        fields = ["nombre", "orden", "activo"]


class MotivoPerdidaForm(forms.ModelForm):
    class Meta:
        model = MotivoPerdida
        fields = ["nombre", "orden", "activo"]


class ProximaAccionForm(forms.ModelForm):
    class Meta:
        model = ProximaAccion
        fields = ["nombre", "orden", "activo"]
