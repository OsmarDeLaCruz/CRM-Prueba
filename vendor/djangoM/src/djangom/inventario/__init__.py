"""Inventario: almacenes, existencias, el libro de movimientos (kardex), costo promedio, reservas y conteo físico.

Estado: en incubación (docs/dominio.md). Sin uso real todavía. La regla que manda el diseño viene de los POS de Hatch:
las carreras de «otro dispositivo con copia vieja lo revierte» se evitan con registros que solo se insertan. Un
movimiento nunca se edita ni se borra; una corrección es un renglón nuevo de reverso.

App de Django (`djangom.inventario`, label `djangom_inventario`). Depende de djangom.catalogo (`Producto.inventariable`,
y su JSON de búsqueda para autocompletar), djangom.folios, djangom.auditoria, djangom.permisos, djangom.web y
djangom.ui; en las pantallas usa djangom.periodo, djangom.exportar y djangom.importar.

    INSTALLED_APPS = [..., "djangom.folios", "djangom.catalogo", "djangom.inventario"]
    urlpatterns = [..., path("inventario/", include("djangom.inventario.urls"))]

    from djangom.inventario import servicios as inventario
    inventario.entrada(producto, almacen, 10, Decimal("12.50"), referencia=compra, usuario=u)
    inventario.salida(producto, None, 3, referencia=pedido, usuario=u)     # None: el almacén por defecto
    inventario.disponible(producto)
    inventario.liberar(reserva, cantidad=2, usuario=u)                     # parcial: una reserva, no el documento
    inventario.valuar(corte=date(2026, 10, 31), almacen=almacen)           # {producto: existencia, unitario, total}

API completa y reglas en `servicios`; la del costo promedio, en `costo`. Comando `recalcular_existencias
[--corregir]`: reconstruye el saldo desde el libro y reporta diferencias.

Mínimo de existencia: `Producto.extra["inventario_minimo"]` (un número; la llave cambia con INVENTARIO_LLAVE_MINIMO).
Se compara con la existencia del almacén filtrado o, sin filtro, con la de todos. Va en `extra` y no en un campo
propio mientras catálogo no traiga uno: el inventario no edita el modelo de otro módulo.

En la ficha del producto del catálogo: {% include "djangom/inventario/del_producto.html" with producto=producto %}.

Ajustes (`DJANGOM`): INVENTARIO_PERMITIR_NEGATIVO (False), INVENTARIO_SERIE_MOVIMIENTOS («inventario»),
INVENTARIO_SERIE_CONTEOS («conteos_inventario»), INVENTARIO_PERMISOS (True: registra el módulo «inventario» en
ready()), INVENTARIO_LLAVE_MINIMO («inventario_minimo»), INVENTARIO_POR_PAGINA (50), PLANTILLA_BASE.

Los modelos se reexportan perezosos: Django importa este paquete antes de tener listas las apps.
"""

_PEREZOSOS = {
    "Almacen": "models",
    "Conteo": "models",
    "ConteoPartida": "models",
    "Existencia": "models",
    "Movimiento": "models",
    "Reserva": "models",
    "SinExistencia": "servicios",
}

__all__ = list(_PEREZOSOS)


def __getattr__(nombre: str):
    modulo = _PEREZOSOS.get(nombre)
    if modulo is None:
        raise AttributeError(f"module {__name__!r} has no attribute {nombre!r}")
    from importlib import import_module

    return getattr(import_module(f".{modulo}", __name__), nombre)
