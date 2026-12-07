"""Los documentos de pagos para el cliente o el proveedor: el recibo y el estado de cuenta, en PDF y Excel.

El PDF sale de una plantilla HTML neutra (colores en tokens --dm-*, CSS en línea) con djangom.exportar.html_a_pdf
(WeasyPrint, extra `pdf`; sin él lanza `DependenciaFaltante`). El encabezado sale de DJANGOM["PAGOS_EMISOR"] o, si el
proyecto no lo dio, de djangom.documentos.pdf.emisor (DOCUMENTOS_EMISOR o VENTAS_EMISOR, las mismas llaves). Los montos ya vienen de
`saldos`: aquí solo se acomodan.
"""

from django.template.loader import render_to_string
from django.utils import timezone

from djangom.documentos.letras import importe_con_letra
from djangom.documentos.pdf import css, emisor
from djangom.exportar import Columna, Metadatos, Tabla, html_a_pdf

from .models import CERO, Direccion


def total_de(filas) -> object:
    """Lo que el recibo dice que se movió: la suma de sus filas de caja (una aplicación de anticipo suma cero)."""
    return sum((f.monto for f in filas if f.en_caja), CERO)


def contexto_recibo(filas) -> dict:
    primera = filas[0]
    total = total_de(filas)
    aplicado = sum((f.monto for f in filas if not f.en_caja and f.tiene_documento), CERO)
    return {
        "filas": filas,
        "pago": primera,
        "contacto": primera.contacto,
        "persona": primera.persona,
        "beneficiario": primera.beneficiario_nombre,
        "total": total,
        "aplicado": aplicado,
        # Lo que el documento dice que se movió, sin signo: la devolución y el reverso lo dicen en su título.
        "importe": abs(total or aplicado),
        "con_letra": importe_con_letra(abs(total or aplicado), primera.moneda),
        "es_devolucion": primera.tipo == "devolucion",
        "es_cobro": primera.direccion == Direccion.COBRO,
        "es_reverso": all(f.tipo == "reverso" for f in filas),
        "emisor": emisor("PAGOS_EMISOR", documento=primera),
        "css": css(),
        "generado": timezone.localtime(),
    }


def html_recibo(filas) -> str:
    return render_to_string("djangom/pagos/recibo_pdf.html", contexto_recibo(filas))


def pdf_recibo(filas) -> bytes:
    return html_a_pdf(html_recibo(filas))


def nombre_recibo(filas) -> str:
    return f"Recibo {filas[0].folio}.pdf"


def html_cuenta(estado, periodo=None) -> str:
    contexto = {
        "e": estado,
        "periodo": periodo,
        "emisor": emisor("PAGOS_EMISOR", documento=estado),
        "es_cobro": estado.direccion == Direccion.COBRO,
        "css": css(),
        "generado": timezone.localtime(),
    }
    return render_to_string("djangom/pagos/cuenta_pdf.html", contexto)


def pdf_cuenta(estado, periodo=None) -> bytes:
    return html_a_pdf(html_cuenta(estado, periodo))


def nombre_cuenta(estado) -> str:
    return f"Estado de cuenta {estado.contacto.nombre}"


def tabla_cuenta(estado, periodo=None) -> Tabla:
    columnas = [
        Columna("fecha", "Fecha", "fecha"), Columna("concepto", "Concepto", ancho=34),
        Columna("documento", "Documento", ancho=22), Columna("folio", "Recibo"), Columna("cargo", "Cargo", "dinero"),
        Columna("abono", "Abono", "dinero"), Columna("saldo", "Saldo", "dinero"),
    ]  # fmt: skip
    filas = [{"fecha": estado.desde, "concepto": "Saldo inicial", "documento": "", "folio": "", "cargo": None,
              "abono": None, "saldo": estado.saldo_inicial}]  # fmt: skip
    filas += [
        {"fecha": m.fecha, "concepto": m.concepto, "documento": m.documento, "folio": m.pago.folio if m.pago else "",
         "cargo": m.cargo or None, "abono": m.abono or None, "saldo": m.saldo}
        for m in estado.movimientos
    ]  # fmt: skip
    totales = {"concepto": "Totales", "cargo": estado.cargos, "abono": estado.abonos, "saldo": estado.saldo_final}
    return Tabla(f"Estado de cuenta {estado.moneda}", columnas, filas, periodo=periodo, totales=totales)


def metadatos_cuenta(estado, por: str) -> Metadatos:
    return Metadatos(por=por, filtros=[("Contacto", estado.contacto.nombre), ("Moneda", estado.moneda)])
