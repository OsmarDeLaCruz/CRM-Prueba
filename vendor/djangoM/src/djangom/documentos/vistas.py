"""Lo que comparten las vistas de la captura de documentos (ventas, compras)."""

from django.template.loader import render_to_string

from .letras import importe_con_letra
from .pdf import desglose


def totales(documento, calculado, error: str = "") -> str:
    """El bloque de totales (`_totales.html`) del documento con sus montos ya escritos y su DocumentoCalculado, para
    pintarlo de nuevo tras el recálculo de la captura."""
    contexto = {
        "documento": documento,
        "desglose": desglose(calculado),
        "con_letra": importe_con_letra(documento.total, documento.moneda),
        "error_general": error,
    }
    return render_to_string("djangom/documentos/_totales.html", contexto)
