"""Genera los dos Excel de muestra del formato que espera el importador de históricos (Configuración, Importar datos).

Uso: uv run python herramientas/ejemplos_historicos.py [carpeta]   (por defecto docs/ejemplos/historicos/)

Los nombres de cliente son ficticios: para probar con ellos hay que dar de alta antes un cliente con ese nombre.
"""

import sys
from datetime import date
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font

CLIENTE = "Lácteos del Bajío, S.A. de C.V."

COTIZACIONES = [
    ["Folio", "Fecha", "Cliente", "Vendedor", "Total", "Moneda", "Estado", "Razón social"],
    ["C-1001", date(2019, 3, 15), CLIENTE, "Pedro", 12500.5, "MXN", "Aceptada", "COEBSA"],
    ["C-1002", "16/03/2019", CLIENTE, "Pedro", "$8,300.00", "USD", "Perdida", "CDM Pumps"],
    ["C-1003", "02/04/2019", CLIENTE, "", "950", "", "Enviada", ""],
]
ORDENES = [
    ["Folio", "Fecha", "Cliente", "Bomba", "Motor", "Sello", "Cople", "Recorte", "Vendedor", "Número de serie"],
    [5001, date(2018, 2, 1), CLIENTE, "Goulds 3196", "10 HP", "Tipo 21", "L-100", "8 1/2", "Pedro", "GL-778899"],
    [5002, "15/02/2018", CLIENTE, "Goulds 3196", "7.5 HP", "", "", "", "", 445566],
    [5003, "", "Cliente que ya no existe", "", "", "", "", "", "", ""],
]


def libro(filas, destino: Path) -> Path:
    wb = Workbook()
    hoja = wb.active
    hoja.title = "Datos"
    for fila in filas:
        hoja.append(fila)
    for celda in hoja[1]:
        celda.font = Font(bold=True)
    for letra, ancho in zip("ABCDEFGHIJ", (12, 14, 34, 14, 14, 14, 14, 14, 14, 18), strict=False):
        hoja.column_dimensions[letra].width = ancho
    for fila in hoja.iter_rows(min_row=2, max_col=2):
        if isinstance(fila[1].value, date):
            fila[1].number_format = "dd/mm/yyyy"
    wb.save(destino)
    return destino


def generar(carpeta: Path) -> list[Path]:
    carpeta.mkdir(parents=True, exist_ok=True)
    return [
        libro(COTIZACIONES, carpeta / "ejemplo-cotizaciones-historicas.xlsx"),
        libro(ORDENES, carpeta / "ejemplo-ot-historicas.xlsx"),
    ]


if __name__ == "__main__":
    destino = (
        Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent.parent / "docs/ejemplos/historicos"
    )
    for ruta in generar(destino):
        print(ruta)
