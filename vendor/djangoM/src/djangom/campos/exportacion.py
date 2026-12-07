"""Los campos personalizados en un export de djangom.exportar.

tabla = Tabla("Contactos", [Columna("nombre", "Nombre"), *columnas_exportar(Contacto)], filas)
leer = lector_exportar(Contacto)      # uno por export: guarda los nombres de usuario ya consultados
filas = ({"nombre": c.nombre, **leer(c)} for c in qs.iterator(chunk_size=CHUNK_EXPORTE))
"""

from collections.abc import Callable

from djangom.exportar import Columna

from . import servicios, tipos
from .models import Tipo

_COLUMNA = {Tipo.NUMERO: "entero", Tipo.DECIMAL: "decimal", Tipo.FECHA: "fecha"}


def columnas_exportar(modelo, *, inactivos: bool = False) -> list[Columna]:
    return [
        Columna(c.llave, c.etiqueta, _COLUMNA.get(c.tipo, "texto"))
        for c in servicios.definiciones(modelo, inactivos=inactivos)
    ]


def lector_exportar(modelo, *, inactivos: bool = False) -> Callable[[object], dict]:
    """Una función objeto → {llave: valor de celda}: números y fechas reales, lo demás como lo lee una persona."""
    definidos = list(servicios.definiciones(modelo, inactivos=inactivos))
    nombre_de = tipos.nombres_de_usuarios()

    def leer(objeto) -> dict:
        guardados = servicios.crudos(objeto)
        fila = {}
        for campo in definidos:
            guardado = guardados.get(campo.clave)
            if campo.tipo in _COLUMNA:
                fila[campo.llave] = tipos.a_python(campo, guardado)
            else:
                fila[campo.llave] = tipos.texto(campo, guardado, nombre_de)
        return fila

    return leer
