"""Utilidades puras de fecha en español: meses, sumas de meses, textos cortos y el mismo día en otro año.

Sin ORM ni settings: solo `dia_largo` lee la fecha local cuando no le pasan `hoy`.
"""

import calendar
from datetime import date

from django.utils import timezone

MESES = [
    "enero", "febrero", "marzo", "abril", "mayo", "junio",
    "julio", "agosto", "septiembre", "octubre", "noviembre", "diciembre",
]  # fmt: skip
MESES_CORTOS = ["ene", "feb", "mar", "abr", "may", "jun", "jul", "ago", "sep", "oct", "nov", "dic"]
DIAS_SEMANA = ["lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo"]


def restar_meses(fecha: date, meses: int) -> date:
    """Mismo día `meses` atrás; si no existe (31 → 30 de junio), el último día del mes."""
    total = fecha.year * 12 + (fecha.month - 1) - meses
    anio, mes = divmod(total, 12)
    mes += 1
    dia = min(fecha.day, calendar.monthrange(anio, mes)[1])
    return date(anio, mes, dia)


def sumar_meses(fecha: date, meses: int) -> date:
    return restar_meses(fecha, -meses)


def inicio_de_mes(fecha: date) -> date:
    return fecha.replace(day=1)


def fin_de_mes(fecha: date) -> date:
    return fecha.replace(day=calendar.monthrange(fecha.year, fecha.month)[1])


def nombre_mes(mes: int, corto: bool = False) -> str:
    return (MESES_CORTOS if corto else MESES)[mes - 1]


def fecha_corta(fecha: date | None, con_anio: bool = True) -> str:
    """'17 sep 2026' (o '17 sep')."""
    if not fecha:
        return ""
    base = f"{fecha.day} {MESES_CORTOS[fecha.month - 1]}"
    return f"{base} {fecha.year}" if con_anio else base


def rango_texto(desde: date, hasta: date) -> str:
    """«9 oct 2026», «1 al 9 oct 2026», «15 sep al 9 oct 2026», «15 dic 2025 al 9 ene 2026»: el año una vez."""
    if desde == hasta:
        return fecha_corta(desde)
    if desde.year != hasta.year:
        return f"{fecha_corta(desde)} al {fecha_corta(hasta)}"
    if desde.month != hasta.month:
        return f"{fecha_corta(desde, con_anio=False)} al {fecha_corta(hasta)}"
    return f"{desde.day} al {fecha_corta(hasta)}"


def dia_largo(fecha: date | None, hoy: date | None = None) -> str:
    """'jueves 1 oct' ('jueves 7 ene 2027' si no es del año de `hoy`): la fecha de una tarea en una frase."""
    if not fecha:
        return ""
    hoy = hoy or timezone.localdate()
    return f"{DIAS_SEMANA[fecha.weekday()]} {fecha_corta(fecha, con_anio=fecha.year != hoy.year)}"


def mismo_dia_en(fecha: date, anio: int) -> date:
    """La misma fecha en otro año. El último día de un mes va al último día de ese mes en el otro
    año: febrero completo es 1-28 o 1-29 según el año, y un corte al 28 de febrero de un año no
    bisiesto llega al 29 en uno bisiesto («al cierre de febrero»)."""
    if fecha.day == calendar.monthrange(fecha.year, fecha.month)[1]:
        return date(anio, fecha.month, calendar.monthrange(anio, fecha.month)[1])
    return fecha.replace(year=anio)


def siguiente_cumpleanos(nacimiento: date, desde: date) -> date:
    """Próximo cumpleaños a partir de `desde` (inclusive). El 29 de feb se celebra el 28 en años no bisiestos."""
    for anio in (desde.year, desde.year + 1):
        try:
            fecha = nacimiento.replace(year=anio)
        except ValueError:
            fecha = date(anio, 2, 28)
        if fecha >= desde:
            return fecha
    return fecha


def formato_antiguedad(anios: int, meses: int, dias: int) -> str:
    """'25 años, 6 meses' · '8 meses' · '3 semanas' · '5 días'."""
    if anios == 0 and meses == 0:
        if dias >= 7:
            semanas = dias // 7
            return f"{semanas} semana{'s' if semanas != 1 else ''}"
        return f"{dias} día{'s' if dias != 1 else ''}"
    partes = []
    if anios:
        partes.append(f"{anios} año{'s' if anios != 1 else ''}")
    if meses:
        partes.append(f"{meses} mes{'es' if meses != 1 else ''}")
    return ", ".join(partes)
