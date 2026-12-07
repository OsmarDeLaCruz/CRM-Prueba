"""Rutas, variables y condiciones: el único lenguaje de las reglas, sin plantillas ni eval.

    leer({"evento": {"salida": {"id": 7}}}, "evento.salida.id")     # 7
    sustituir({"id": "{{evento.salida.id}}"}, variables)              # {"id": 7}: un marcador solo conserva su tipo
    sustituir("Ficha {{evento.object_id}}", variables)                # "Ficha 7"
    cumple({"todas": [{"campo": "evento.salida.total", "op": ">", "valor": 100}]}, variables)

Una ruta es texto separado por puntos; un tramo de dígitos indexa una lista.
"""

import re
from decimal import Decimal, InvalidOperation

MARCADOR = re.compile(r"\{\{\s*([A-Za-z0-9_.]+)\s*\}\}")
SOLO_MARCADOR = re.compile(r"^\{\{\s*([A-Za-z0-9_.]+)\s*\}\}$")
_FALTA = object()


class ErrorDeRegla(Exception):
    """Una ruta que no existe, una comparación entre tipos que no se comparan: la ejecución falla con este motivo."""


def leer(variables, ruta: str, *, defecto=_FALTA):
    actual = variables
    for tramo in ruta.split("."):
        if isinstance(actual, dict) and tramo in actual:
            actual = actual[tramo]
        elif isinstance(actual, list) and tramo.isdigit() and int(tramo) < len(actual):
            actual = actual[int(tramo)]
        else:
            if defecto is not _FALTA:
                return defecto
            raise ErrorDeRegla(f"La variable {{{{{ruta}}}}} no existe (falta «{tramo}»).")
    return actual


def sustituir(valor, variables):
    if isinstance(valor, str):
        solo = SOLO_MARCADOR.match(valor)
        if solo:
            return leer(variables, solo.group(1))

        def texto(m):
            dato = leer(variables, m.group(1))
            if isinstance(dato, dict | list):
                raise ErrorDeRegla(f"{{{{{m.group(1)}}}}} no es un valor simple: no se puede poner dentro de un texto.")
            return "" if dato is None else str(dato)

        return MARCADOR.sub(texto, valor)
    if isinstance(valor, dict):
        return {k: sustituir(v, variables) for k, v in valor.items()}
    if isinstance(valor, list):
        return [sustituir(v, variables) for v in valor]
    return valor


def cumple(grupo: dict | None, variables) -> bool:
    """Un grupo vacío se cumple."""
    if not grupo:
        return True
    if "todas" in grupo:
        return all(_elemento(c, variables) for c in grupo["todas"])
    if "alguna" in grupo:
        return any(_elemento(c, variables) for c in grupo["alguna"])
    raise ErrorDeRegla("Un grupo de condiciones lleva `todas` o `alguna`.")


def _elemento(condicion: dict, variables) -> bool:
    if "campo" not in condicion:
        return cumple(condicion, variables)
    op = condicion["op"]
    valor = condicion.get("valor")
    actual = leer(variables, condicion["campo"], defecto=_FALTA_CAMPO)
    if op == "existe":
        return (actual is not _FALTA_CAMPO) == (True if valor is None else valor)
    if actual is _FALTA_CAMPO:
        return False  # un campo que no viene no es igual, ni mayor, ni contiene nada
    if op == "=":
        return _igual(actual, valor)
    if op == "!=":
        return not _igual(actual, valor)
    if op == "en":
        return any(_igual(actual, v) for v in valor)
    if op == "contiene":
        if isinstance(actual, str):
            return str(valor).casefold() in actual.casefold()
        if isinstance(actual, list | dict):
            return any(_igual(v, valor) for v in actual) if isinstance(actual, list) else valor in actual
        raise ErrorDeRegla(f"«contiene» necesita texto o lista en {condicion['campo']}.")
    a, b = _comparables(actual, valor, condicion["campo"])
    return {">": a > b, ">=": a >= b, "<": a < b, "<=": a <= b}[op]


_FALTA_CAMPO = object()


def _numero(valor):
    if isinstance(valor, bool):
        return None
    if isinstance(valor, int | float | Decimal):
        numero = Decimal(str(valor))
    elif isinstance(valor, str):
        try:
            numero = Decimal(valor)
        except InvalidOperation:
            return None
    else:
        return None
    # "nan" o "inf" en un dato de terceros: comparar con ellos lanza InvalidOperation, no es un número para reglas.
    return numero if numero.is_finite() else None


def _igual(a, b) -> bool:
    """Los importes llegan como texto ("1500.00", de un Decimal): contra un número se comparan como número."""
    if isinstance(a, str) != isinstance(b, str):
        na, nb = _numero(a), _numero(b)
        if na is not None and nb is not None:
            return na == nb
    return a == b


def _comparables(a, b, campo: str):
    na, nb = _numero(a), _numero(b)
    if na is not None and nb is not None:
        return na, nb
    if isinstance(a, str) and isinstance(b, str):
        return a, b  # fechas ISO y textos: orden de texto
    raise ErrorDeRegla(f"No se puede comparar {campo} ({type(a).__name__}) con {type(b).__name__}.")
