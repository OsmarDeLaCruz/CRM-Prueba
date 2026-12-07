"""Filtros activos de un formulario GET como chips «Etiqueta valor ×»: la × es la URL actual sin ese filtro.

No se muestran los campos ocultos, los que llevan `widget.attrs["data-dm-sin-chip"]` ni los de `excluir`.
"""

from dataclasses import dataclass
from datetime import date, datetime

from django import forms
from django.core.exceptions import ValidationError
from django.utils import timezone

from djangom.fechas import fecha_corta
from djangom.ui.pestanas import PARAMETROS_DE_PAGINA


@dataclass(frozen=True)
class Chip:
    nombre: str  # el del campo
    etiqueta: str
    valor: str
    quitar: str  # URL sin el filtro


def _vacio(valor) -> bool:
    if isinstance(valor, list | tuple):
        return not any(str(v).strip() for v in valor)
    return valor is None or valor is False or str(valor).strip() == ""


def _opciones(campo) -> dict[str, str]:
    planas = {}
    for clave, texto in campo.choices:
        if isinstance(texto, list | tuple):
            planas.update({str(k): str(t) for k, t in texto})
        else:
            planas[str(clave)] = str(texto)
    return planas


def _fecha(valor) -> str:
    if isinstance(valor, datetime):
        valor = timezone.localtime(valor).date() if timezone.is_aware(valor) else valor.date()
    return fecha_corta(valor) if isinstance(valor, date) else str(valor)


def legible(campo: forms.Field, valor) -> str:
    """El valor como lo lee una persona: la etiqueta de la opción, «Sí»/«No», «1 nov 2026». "" si no es un filtro."""
    valores = [v for v in (valor if isinstance(valor, list | tuple) else [valor]) if str(v).strip()]
    try:
        if isinstance(campo, forms.NullBooleanField):
            dato = campo.to_python(valor)
            return "" if dato is None else ("Sí" if dato else "No")
        if isinstance(campo, forms.BooleanField):
            return "Sí" if campo.to_python(valor) else ""
        # label_from_instance y no str(obj): la etiqueta que el form ya define para sus opciones.
        if isinstance(campo, forms.ModelMultipleChoiceField):
            return ", ".join(str(campo.label_from_instance(o)) for o in campo.clean(valores))
        if isinstance(campo, forms.ModelChoiceField):
            objeto = campo.to_python(valores[0])
            return "" if objeto is None else str(campo.label_from_instance(objeto))
        if isinstance(campo, forms.ChoiceField):
            opciones = _opciones(campo)
            return ", ".join(opciones.get(str(v), str(v)) for v in valores)
        if isinstance(campo, forms.DateField | forms.DateTimeField):
            return ", ".join(_fecha(campo.to_python(v)) for v in valores)
    except (ValidationError, ValueError, TypeError):
        pass
    return ", ".join(str(v).strip() for v in valores)


def _parametros(campo: forms.Field, nombre: str) -> list[str]:
    widget = campo.widget
    if isinstance(widget, forms.MultiWidget):
        return [nombre + sufijo for sufijo in widget.widgets_names]
    return [nombre]


def _sin(get, parametros) -> str:
    consulta = get.copy()
    for p in (*PARAMETROS_DE_PAGINA, *parametros):
        consulta.pop(p, None)
    return f"?{consulta.urlencode()}" if consulta else "?"


def chips(form: forms.Form, get, excluir=()) -> tuple[list[Chip], str]:
    """(chips, URL sin ninguno de esos filtros). `get` es request.GET: las URL conservan lo demás (periodo, orden)."""
    datos = form.data if form.is_bound else get
    lista, todos = [], []
    for nombre, campo in form.fields.items():
        widget = campo.widget
        if nombre in excluir or widget.is_hidden or widget.attrs.get("data-dm-sin-chip") is not None:
            continue
        parametro = form.add_prefix(nombre)
        valor = widget.value_from_datadict(datos, form.files, parametro)
        if _vacio(valor):
            continue
        texto = legible(campo, valor)
        if not texto:
            continue
        parametros = _parametros(campo, parametro)
        todos += parametros
        lista.append(Chip(nombre, str(form[nombre].label or nombre), texto, _sin(get, parametros)))
    return lista, _sin(get, todos)
