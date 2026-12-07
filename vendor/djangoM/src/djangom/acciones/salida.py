"""Lo que devuelve una acción, en JSON: lo que guarda la bitácora y lo que recibe un agente."""

import dataclasses
from datetime import date, datetime, time
from decimal import Decimal
from uuid import UUID

from django.db import models
from pydantic import BaseModel


def a_json(valor):
    """Un modelo queda como {"modelo", "id", "texto"}: el agente pide el detalle con la acción de lectura."""
    if valor is None or isinstance(valor, bool | int | float | str):
        return valor
    if isinstance(valor, models.Model):
        return {"modelo": valor._meta.label_lower, "id": a_json(valor.pk), "texto": str(valor)}
    if isinstance(valor, BaseModel):
        return valor.model_dump(mode="json")
    if isinstance(valor, Decimal | UUID):
        return str(valor)
    if isinstance(valor, datetime | date | time):
        return valor.isoformat()
    if dataclasses.is_dataclass(valor) and not isinstance(valor, type):
        return {f.name: a_json(getattr(valor, f.name)) for f in dataclasses.fields(valor)}
    if isinstance(valor, dict):
        return {str(k): a_json(v) for k, v in valor.items()}
    if isinstance(valor, list | tuple | set | frozenset | models.QuerySet):
        return [a_json(v) for v in valor]
    return str(valor)
