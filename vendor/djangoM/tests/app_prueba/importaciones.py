"""Importaciones de prueba para tests/test_importar.py."""

from djangom.importar import ErrorDeFila, Importacion
from djangom.importar import columnas as col

from .models import Registro


class ImportarRegistros(Importacion):
    modelo = Registro
    llave = "clave"
    columnas = [
        col.Texto("clave", "Clave", encabezados=["Código", "ID"]),
        col.Texto("nombre", "Nombre", encabezados=["Descripción"], requerida=True),
        col.Entero("cantidad", "Cantidad", minimo=0),
        col.Decimal("precio", "Precio", encabezados=["Precio unitario $"]),
        col.Fecha("fecha", "Fecha", encabezados=["Fecha de alta"], futura=False),
        col.Booleano("activo", "Activo", encabezados=["¿Activo?"]),
        col.Telefono("telefono", "Teléfono", encabezados=["Celular"]),
        col.Opcion("tipo", "Tipo", encabezados=["Prioridad"]),
        col.Texto("notas", "Notas", encabezados=["Observaciones"]),
    ]

    def revisar(self, fila, existente):
        """Una regla entre columnas, como la de RFC y tipo de persona de cimejal (t 2)."""
        if fila.get("tipo") == Registro.Tipo.ALTA and fila.get("cantidad") == 0:
            raise ErrorDeFila("Un registro de alta prioridad no puede tener cantidad 0.")


class ImportarSinLlave(Importacion):
    """Sin llave: cada fila es un registro nuevo."""

    modelo = Registro
    columnas = [col.Texto("clave", requerida=True), col.Texto("nombre", requerida=True)]
