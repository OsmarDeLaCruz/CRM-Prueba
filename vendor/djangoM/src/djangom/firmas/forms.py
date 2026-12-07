"""El campo de firma: un widget de formulario normal (lienzo + campo oculto), sin fetch propio.

    from djangom.firmas.forms import CampoFirma

    class CerrarServicioForm(forms.Form):
        nombre = forms.CharField(label="Nombre de quien firma", max_length=160)
        firma = CampoFirma(label="Firma del cliente")

    {% load djangom_firmas %}{% firma_campo form.firma %}

El valor limpio es una `trazo.Captura`. Como el envío es el del formulario, un módulo que ponga formularios en cola sin
conexión (`data-dm-sinconexion`) lo manda igual cuando vuelva la señal.
"""

import json

from django import forms

from djangom.conf import ajuste

from . import servicios, trazo


class WidgetFirma(forms.Widget):
    """Lienzo con pointer events, deshacer y borrar; escribe el JSON del trazo en un campo oculto (firmas/firma.js)."""

    template_name = "djangom/firmas/widget.html"

    def __init__(self, attrs=None, *, ubicacion: bool | None = None):
        super().__init__(attrs)
        self.ubicacion = ubicacion

    def format_value(self, value):
        if isinstance(value, trazo.Captura):
            datos = {**value.trazo}
            if value.capturada_en:
                datos["capturada_en"] = value.capturada_en.isoformat()
            if value.ubicacion:
                datos["ubicacion"] = value.ubicacion
            return json.dumps(datos, separators=(",", ":"))
        if isinstance(value, dict):
            return json.dumps(value, separators=(",", ":"))
        return value or ""

    def get_context(self, name, value, attrs):
        contexto = super().get_context(name, value, attrs)
        pide = ajuste("FIRMAS_UBICACION", False) if self.ubicacion is None else self.ubicacion
        contexto["widget"].update(
            ubicacion=bool(pide),
            min_puntos=trazo.min_puntos(),
            max_puntos=trazo.max_puntos(),
            max_trazos=trazo.max_trazos(),
        )
        return contexto

    def value_omitted_from_data(self, data, files, name):
        return name not in data


class CampoFirma(forms.Field):
    widget = WidgetFirma
    default_error_messages = {"required": "Falta la firma: dibújala en el recuadro."}

    def to_python(self, value):
        if isinstance(value, trazo.Captura):
            return value
        if value in self.empty_values:
            return None
        return trazo.validar(value)

    def validate(self, value):
        if value is None and self.required:
            raise forms.ValidationError(self.error_messages["required"], code="required")


class FirmarForm(forms.Form):
    """El formulario de la vista de firmar: rol, nombre escrito y firma. Con `rol=`, el rol va fijo y oculto, y es el
    único que acepta: un POST con otro rol no pasa la validación. Con `admite=` (rol -> bool, el gancho FIRMAS_PUEDE_FIRMAR)
    solo se ofrecen los roles que el CRM deja firmar."""

    rol = forms.ChoiceField(label="Firma como")
    nombre = forms.CharField(
        label="Nombre de quien firma", max_length=160,
        widget=forms.TextInput(attrs={"autocomplete": "name", "autocapitalize": "words"}),
    )  # fmt: skip
    trazo = CampoFirma(label="Firma")

    def __init__(self, *args, rol: str | None = None, admite=None, **kwargs):
        super().__init__(*args, **kwargs)
        opciones = servicios.roles()
        if rol is not None:
            opciones = {rol: opciones[rol]} if rol in opciones else {}
        if admite is not None:
            opciones = {clave: texto for clave, texto in opciones.items() if admite(clave)}
        self.fields["rol"].choices = list(opciones.items())
        if rol is not None:
            self.fields["rol"].initial = rol
            self.fields["rol"].widget = forms.HiddenInput()
        elif len(opciones) == 1:
            self.fields["rol"].initial = next(iter(opciones))

    def clean_nombre(self):
        try:
            return servicios.nombre_firmante(self.cleaned_data["nombre"])
        except forms.ValidationError as error:
            raise forms.ValidationError(error.message_dict["nombre"]) from None
