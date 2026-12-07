"""Importar un Excel (.xlsx) a cualquier modelo: mapeo de columnas, vista previa con errores por fila y columna, y
aplicación atómica. Se usa desde una vista web (VistaImportar) o desde un comando de consola (ImportarCommand).

App de Django (`djangom.importar`, label `djangom_importar`) solo por su plantilla y su CSS; sin modelos. Requiere el
extra `excel` (openpyxl).

    INSTALLED_APPS = [..., "djangom.importar"]

    from djangom.importar import Importacion, columnas as col

    class ImportarArticulos(Importacion):
        modelo = Articulo
        llave = "clave"
        columnas = [col.Texto("clave", requerida=True), col.Texto("nombre", requerida=True), col.Decimal("precio")]

Unifica lo probado en dos CRM: cimejal (`importar_empresas`) y Creativo (`importar_excel`). Detalle de las reglas en
`importacion`, `columnas` y `lector`; la vista, en `vistas`.
"""

from . import columnas
from .columnas import ErrorDeCelda
from .comando import ImportarCommand
from .importacion import (
    ACTUALIZADO,
    ERROR,
    NUEVO,
    OMITIDA,
    SIN_CAMBIOS,
    ErrorAlAplicar,
    ErrorDeFila,
    Fila,
    Importacion,
    ImportacionInvalida,
    Resultado,
)
from .lector import ErrorDeArchivo, LibroXlsx

__all__ = [
    "ACTUALIZADO",
    "ERROR",
    "NUEVO",
    "OMITIDA",
    "SIN_CAMBIOS",
    "ErrorAlAplicar",
    "ErrorDeArchivo",
    "ErrorDeCelda",
    "ErrorDeFila",
    "Fila",
    "Importacion",
    "ImportacionInvalida",
    "ImportarCommand",
    "LibroXlsx",
    "Resultado",
    "columnas",
]
