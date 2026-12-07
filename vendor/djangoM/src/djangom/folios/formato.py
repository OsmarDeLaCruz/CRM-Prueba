"""Formato del folio: plantilla de `str.format` con placeholders fijos, validada antes de guardarse.

Placeholders:
    {prefijo}  el prefijo de la serie (o el que se pase al pedir el folio)
    {numero}   el consecutivo, rellenado con ceros a `relleno` dígitos; `{numero:05d}` fija el ancho en la plantilla
    {anio}     año de cuatro dígitos (2026)
    {anio2}    año de dos dígitos (26)
    {mes}      mes de dos dígitos (10)
    {mes_abr}  mes abreviado en mayúsculas (OCT)

Una serie que reinicia cada año tiene que llevar el año en el formato, y una que reinicia cada mes, año y mes: si no,
el folio 001 de enero sería igual al 001 del año pasado.
"""

import string
from datetime import date

from django.core.exceptions import ValidationError

from djangom.fechas import MESES_CORTOS

PLACEHOLDERS = frozenset({"prefijo", "numero", "anio", "anio2", "mes", "mes_abr"})
FORMATO_POR_DEFECTO = "{prefijo}{numero}"


class Reinicio:
    NUNCA = "nunca"
    ANUAL = "anual"
    MENSUAL = "mensual"
    OPCIONES = [(NUNCA, "Nunca"), (ANUAL, "Cada año"), (MENSUAL, "Cada mes")]


class _Numero(int):
    """Entero que, sin especificación de formato, se rellena con ceros al ancho de la serie."""

    relleno = 0

    def __new__(cls, valor: int, relleno: int):
        numero = super().__new__(cls, valor)
        numero.relleno = relleno
        return numero

    def __format__(self, especificacion: str) -> str:
        if especificacion:
            return format(int(self), especificacion)
        return str(int(self)).zfill(self.relleno)


def periodo_de(reinicio: str, dia: date) -> str:
    """La llave del contador para ese día: '' (nunca reinicia), '2026' (anual) o '2026-10' (mensual)."""
    if reinicio == Reinicio.ANUAL:
        return f"{dia.year:04d}"
    if reinicio == Reinicio.MENSUAL:
        return f"{dia.year:04d}-{dia.month:02d}"
    return ""


def formatear(formato: str, *, prefijo: str, numero: int, relleno: int, dia: date) -> str:
    return formato.format(
        prefijo=prefijo,
        numero=_Numero(numero, relleno),
        anio=dia.year,
        anio2=f"{dia.year % 100:02d}",
        mes=f"{dia.month:02d}",
        mes_abr=MESES_CORTOS[dia.month - 1].upper(),
    )


def validar_formato(formato: str, reinicio: str = Reinicio.NUNCA) -> None:
    """ValidationError si el formato usa algo fuera de los placeholders, no lleva el número o no distingue el periodo."""
    if reinicio not in {Reinicio.NUNCA, Reinicio.ANUAL, Reinicio.MENSUAL}:
        raise ValidationError(f"Reinicio desconocido: «{reinicio}».")
    try:
        campos = [campo for _, campo, _, _ in string.Formatter().parse(formato) if campo is not None]
    except ValueError as error:
        raise ValidationError(f"El formato de folio «{formato}» no se puede leer: {error}.") from error
    for campo in campos:
        if campo not in PLACEHOLDERS:
            validos = ", ".join(f"{{{p}}}" for p in sorted(PLACEHOLDERS))
            raise ValidationError(f"El formato de folio usa «{{{campo}}}»; solo se permiten {validos}.")
    if any(conversion for _, _, _, conversion in string.Formatter().parse(formato)):
        raise ValidationError("El formato de folio no admite conversiones (!r, !s, !a).")
    if "numero" not in campos:
        raise ValidationError("El formato de folio tiene que llevar {numero}.")
    tiene_anio = bool({"anio", "anio2"} & set(campos))
    tiene_mes = bool({"mes", "mes_abr"} & set(campos))
    if reinicio == Reinicio.ANUAL and not tiene_anio:
        raise ValidationError("Una serie que reinicia cada año tiene que llevar {anio} o {anio2} en el formato.")
    if reinicio == Reinicio.MENSUAL and not (tiene_anio and tiene_mes):
        raise ValidationError(
            "Una serie que reinicia cada mes tiene que llevar el año ({anio} o {anio2}) y el mes ({mes} o {mes_abr})."
        )
    try:
        formatear(formato, prefijo="X", numero=1, relleno=1, dia=date(2026, 1, 1))
    except (ValueError, TypeError, KeyError, IndexError, AttributeError) as error:
        raise ValidationError(f"El formato de folio «{formato}» no se puede aplicar: {error}.") from error
