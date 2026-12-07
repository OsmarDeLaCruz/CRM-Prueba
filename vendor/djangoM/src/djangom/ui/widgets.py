"""Widgets de formulario que traen su comportamiento en los JS de djangom/ui.

`Autocompletar(url)`: para un ModelChoiceField con demasiadas opciones para un <select> (contactos, productos). Pinta
un campo de texto con data-dm-autocompletar (autocompletar.js) que busca en `url` con ?q= y un hidden con el id, que
es lo que viaja. El field valida contra su queryset como siempre: lo que el endpoint no ofrezca tampoco entra.

    from django.urls import reverse_lazy
    from djangom.ui.widgets import Autocompletar

    widgets = {"contacto": Autocompletar(reverse_lazy("djangom_contactos:buscar"))}

`crear=url` (opcional, de Creativo): sin coincidencia exacta la lista ofrece «Agregar «texto»», que hace POST con
`nombre` a `url` y deja elegido lo creado. Esa vista escribe: en un CRM es una acción del catálogo
(`acciones.ejecutar("contactos.crear", request.user, …)`), con su permiso, y responde {id, nombre, detalle?} o
{"error": "…"} con 4xx. Sin `crear` no hay alta.
"""

from django import forms
from django.core.exceptions import ValidationError


class Autocompletar(forms.Widget):
    template_name = "djangom/ui/autocompletar.html"

    def __init__(self, url, attrs=None, placeholder: str = "Escribe para buscar", crear=None):
        super().__init__({"placeholder": placeholder, **(attrs or {})})
        self.url = url
        self.crear = crear
        self.choices = []  # el ModelChoiceField pone aquí su iterador de opciones (con el queryset)

    def __deepcopy__(self, memo):
        copia = super().__deepcopy__(memo)
        copia.choices = self.choices
        return copia

    def texto_de(self, valor) -> str:
        """El nombre del elegido, como lo pinta el field (label_from_instance), para el campo de texto."""
        if valor in (None, ""):
            return ""
        queryset = getattr(self.choices, "queryset", None)
        if queryset is None:
            return next((str(texto) for clave, texto in self.choices if str(clave) == str(valor)), "")
        try:
            objeto = queryset.filter(pk=valor).first()
        except (ValueError, TypeError, ValidationError):
            return ""
        return self.choices.field.label_from_instance(objeto) if objeto is not None else ""

    def get_context(self, name, value, attrs):
        contexto = super().get_context(name, value, attrs)
        contexto["widget"]["url"] = str(self.url)
        contexto["widget"]["crear"] = str(self.crear) if self.crear else ""
        contexto["widget"]["texto"] = self.texto_de(value)
        return contexto

    def format_value(self, value):
        return "" if value is None else str(value)
