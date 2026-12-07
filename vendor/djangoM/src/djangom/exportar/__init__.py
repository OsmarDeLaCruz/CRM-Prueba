"""Exportar una tabla a Excel (openpyxl) y a PDF (WeasyPrint), definida una sola vez: columnas, tipos y formato.

    tabla = Tabla(
        "Ventas por mes",
        [Columna("mes", "Mes", "fecha"), Columna("pedidos", "Pedidos", "entero"), Columna("total", "Total", "dinero")],
        filas,                                   # diccionarios, secuencias u objetos
        periodo=periodo,                         # djangom.periodo: subtítulo y sufijo del nombre del archivo
        totales={"mes": "Total", "pedidos": 42, "total": Decimal("1234.50")},
    )
    return respuesta_excel(tabla, "Ventas por mes", metadatos=Metadatos(por=nombre_de(request.user)))
    return respuesta_pdf(tabla, "Ventas por mes", figuras=[Figura("Ventas", columnas(...))])

Extras de djangom: `excel` (openpyxl) y `pdf` (WeasyPrint, que además pide pango del sistema). Los dos se importan
al generar el archivo: sin ellos el resto del CRM funciona y la descarga lanza `DependenciaFaltante`.
Para el PDF, `djangom.exportar` va en INSTALLED_APPS (la plantilla). Ajustes en `settings.DJANGOM`:
`EXPORTAR_MONEDA` («$»), `EXPORTAR_EXCEL_COLORES`, `EXPORTAR_AUTOR`, `EXPORTAR_PDF_PAPEL` («letter»),
`EXPORTAR_MAX_FILAS` (50 mil por tabla; con más, las primeras y un aviso en el archivo; `Tabla.cortada` para la vista)
`EXPORTAR_EXCEL_SOLO_ESCRITURA` (2000: con más filas, el libro de openpyxl en modo de solo escritura) y
`EXPORTAR_SIMULTANEOS` (2: archivos que un proceso arma a la vez; los demás esperan, ver `exportar/turno.py`).
"""

from ._dependencias import DependenciaFaltante
from .excel import generar_excel, nombre_hoja
from .pdf import Figura, generar_pdf, html_a_pdf, html_pdf
from .respuesta import disposicion, nombre_archivo, respuesta_excel, respuesta_pdf
from .tabla import CHUNK_EXPORTE, TIPOS, Columna, Metadatos, Tabla

__all__ = [
    "CHUNK_EXPORTE",
    "TIPOS",
    "Columna",
    "DependenciaFaltante",
    "Figura",
    "Metadatos",
    "Tabla",
    "disposicion",
    "generar_excel",
    "generar_pdf",
    "html_a_pdf",
    "html_pdf",
    "nombre_archivo",
    "nombre_hoja",
    "respuesta_excel",
    "respuesta_pdf",
]
