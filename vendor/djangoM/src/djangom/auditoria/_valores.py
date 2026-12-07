"""Valores de la bitácora: de Python a JSON al escribir y de JSON a texto legible al mostrar.

El JSON pierde los tipos (Decimal, fecha, UUID salen como texto): al mostrar se recuperan con el `to_python` del
campo del modelo, que sigue ahí. Una FK se guarda como {"pk": …, "texto": str(objeto)}: el texto es el de ese
momento, para que el historial se lea igual si el objeto relacionado cambia de nombre o se borra.
"""

from datetime import date, datetime, time, timedelta
from decimal import Decimal
from typing import NamedTuple
from uuid import UUID

from django.core.exceptions import ValidationError
from django.db.models import Field
from django.utils.text import capfirst

from djangom import formato


class Linea(NamedTuple):
    """Un campo de un registro, listo para la plantilla. `antes`/`despues` vacíos ("") son «sin valor»."""

    etiqueta: str
    antes: str
    despues: str

    @property
    def verbo(self) -> str:
        """«fijo» si antes no tenía valor, «quito» si se quedó sin él, «cambio» en lo demás."""
        if not self.antes:
            return "fijo"
        if not self.despues:
            return "quito"
        return "cambio"


def a_json(valor):
    """Un valor crudo de Python a algo que JSON guarda sin pérdida (el texto exacto de un Decimal, no un float)."""
    if valor is None or isinstance(valor, (bool, int, float, str)):
        return valor
    if isinstance(valor, Decimal):
        return str(valor)
    if isinstance(valor, (datetime, date, time)):
        return valor.isoformat()
    if isinstance(valor, UUID):
        return str(valor)
    if isinstance(valor, timedelta):
        return valor.total_seconds()
    return str(valor)


def normal(campo: Field, valor):
    """El valor como lo guardaría el campo, para comparar: "100" y Decimal("100.00") no son un cambio."""
    destino = campo.target_field if campo.is_relation else campo
    try:
        return destino.to_python(valor)
    except ValidationError:
        return valor


def etiqueta(campo: Field | None, nombre: str) -> str:
    return capfirst(campo.verbose_name) if campo is not None else nombre


def legible(campo: Field | None, valor) -> str:
    """El valor guardado en la bitácora como lo lee una persona: la etiqueta de su choice, «Sí»/«No», la fecha en
    español y en la hora local, la cantidad con separador de miles. "" si no había valor."""
    if valor is None or valor == "":
        return ""
    if isinstance(valor, dict):  # FK
        return str(valor.get("texto") or valor.get("pk") or "")
    if campo is None:
        return str(valor)
    python = normal(campo, valor)
    if campo.flatchoices:
        return str(dict(campo.flatchoices).get(python, valor))
    if isinstance(python, bool):
        return "Sí" if python else "No"
    if isinstance(python, datetime):
        return formato.fecha_hora(python)
    if isinstance(python, date):
        return formato.fecha_corta(python)
    if isinstance(python, (Decimal, int, float)) and (numero := formato.a_decimal(python)) is not None:
        # Un DecimalField de dos decimales casi siempre es un importe: 1,661,399.10 y no 1,661,399.1.
        return formato.cifra(numero, 2 if getattr(campo, "decimal_places", None) == 2 else 0)
    return str(python)
