"""Carga inicial de existencias desde Excel con djangom.importar: código, almacén, cantidad y costo.

Cada fila es una entrada (`servicios.entrada`, motivo «Existencia inicial»), con su folio y su registro. Solo para lo
que no tiene historia: si el producto ya tuvo movimientos en ese almacén, la fila es error (subir el archivo dos
veces duplicaría la existencia; lo que ya está se corrige con un ajuste o un conteo). El almacén se escribe por su
clave o su nombre; vacío, el almacén por defecto. Sin costo, el de referencia del catálogo, o cero.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db.models import Q

from djangom.catalogo.models import Producto
from djangom.importar import ErrorDeFila, Importacion
from djangom.importar import columnas as col

from . import servicios
from .models import Almacen, Movimiento

MOTIVO = "Existencia inicial"


class ImportarExistencias(Importacion):
    permiso = "inventario.editar"
    columnas = [
        col.Texto("codigo", "Código", encabezados=["SKU", "Clave", "Producto"], requerida=True, max_largo=40),
        col.Texto("almacen", "Almacén", encabezados=["Almacen", "Clave de almacén"], max_largo=120),
        col.Decimal("cantidad", "Cantidad", encabezados=["Existencia", "Existencias"], decimales=4, requerida=True),
        col.Decimal("costo", "Costo unitario", encabezados=["Costo", "Costo promedio"], decimales=4, minimo=0),
    ]

    def __init__(self, usuario=None):
        super().__init__()
        self.usuario = usuario
        self._vistas: dict = {}

    def validar(self, archivo, nombre: str = ""):
        self._vistas = {}
        return super().validar(archivo, nombre)

    def aplicar(self, resultado, **opciones):
        self._vistas = {}
        return super().aplicar(resultado, **opciones)

    def _almacen(self, texto: str | None) -> Almacen:
        if not texto:
            try:
                return servicios.almacen_por_defecto()
            except ValidationError as error:
                raise ErrorDeFila(" ".join(error.messages)) from None
        almacen = Almacen.objects.filter(Q(clave__iexact=texto) | Q(nombre__iexact=texto)).first()
        if almacen is None:
            raise ErrorDeFila(f"No hay un almacén «{texto}»: créalo antes en Almacenes.")
        if not almacen.activo:
            raise ErrorDeFila(f"El almacén «{almacen}» está inactivo.")
        return almacen

    def revisar(self, fila: dict, existente) -> None:
        producto = Producto.objects.filter(codigo__iexact=fila["codigo"]).first()
        if producto is None:
            raise ErrorDeFila(f"No hay un producto con el código «{fila['codigo']}» en el catálogo.")
        if not producto.inventariable:
            raise ErrorDeFila(f"«{producto}» no lleva inventario: en el catálogo no es inventariable.")
        almacen = self._almacen(fila.get("almacen"))
        if fila["cantidad"] <= 0:
            raise ErrorDeFila("La cantidad tiene que ser mayor que cero.")
        par = (producto.pk, almacen.pk)
        if par in self._vistas:
            raise ErrorDeFila(f"{producto.codigo} en {almacen} ya viene en otra fila: deja una sola.")
        self._vistas[par] = True
        if Movimiento.objects.filter(producto=producto).filter(Q(origen=almacen) | Q(destino=almacen)).exists():
            raise ErrorDeFila(
                f"{producto.codigo} ya tiene movimientos en {almacen}: la carga inicial es para lo que no tiene "
                "historia; corrige con un ajuste o un conteo."
            )
        fila["producto"], fila["almacen_obj"] = producto, almacen
        if fila.get("costo") is None:
            fila["costo"] = producto.costo or Decimal("0")

    def guardar(self, fila: dict, existente):
        return servicios.entrada(
            fila["producto"], fila["almacen_obj"], fila["cantidad"], fila["costo"], usuario=self.usuario, motivo=MOTIVO
        )
