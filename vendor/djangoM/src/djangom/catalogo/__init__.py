"""Catálogo de productos y servicios: datos fiscales del SAT, categorías, configuración de impuestos y listas de precios.

Estado: en incubación (docs/dominio.md). Sin uso real todavía; las reglas que toma de Creativo (Producto,
PartidaPedido) se anotan donde se aplican.

App de Django (`djangom.catalogo`, label `djangom_catalogo`). Depende de djangom.sat, djangom.auditoria,
djangom.permisos, djangom.web, djangom.ui y djangom.texto; en las pantallas usa djangom.exportar, djangom.importar y
djangom.adjuntos (imagen o ficha técnica en el detalle, si el proyecto pone "djangom_catalogo.producto" en
ADJUNTOS_MODELOS).

    INSTALLED_APPS = [..., "djangom.permisos", "djangom.auditoria", "djangom.ui", "djangom.catalogo"]
    urlpatterns = [..., path("catalogo/", include("djangom.catalogo.urls"))]

    from djangom.catalogo import servicios, precio_de
    producto = servicios.crear_producto({"codigo": "A-1", "nombre": "Tornillo", "precio": Decimal("2.50")}, usuario)
    precio_de(producto, lista=mayoreo, cantidad=100)       # Decimal: la regla en djangom.catalogo.precios
    producto.config_impuestos()                             # lo que lee djangom.impuestos

Los documentos (ventas, compras) congelan en su partida el precio y el costo del momento: cambiar el catálogo no toca
lo vendido (Creativo, PartidaPedido.precio_unitario). Para autocompletar usan el JSON de `djangom_catalogo:buscar`
(`?q=&lista=&cantidad=`).

Ajustes (`DJANGOM`): CATALOGO_MODULO («catalogo»), CATALOGO_NOMBRE («Catálogo»), CATALOGO_URL (nombre de URL del
menú; vacío), CATALOGO_REGISTRAR_MODULO (True), CATALOGO_PERMISO_BUSCAR (el permiso del JSON de búsqueda; por defecto
«<módulo>.ver»: un proyecto donde ventas no ve el catálogo pone «ventas.ver»), CATALOGO_POR_PAGINA (50),
PLANTILLA_BASE.

La API que toca modelos se reexporta perezosa: Django importa este paquete antes de tener listas las apps.
"""

_PEREZOSOS = {
    "Categoria": "models",
    "ListaPrecios": "models",
    "PrecioEnLista": "models",
    "Producto": "models",
    "Precio": "precios",
    "precio_con_origen": "precios",
    "precio_de": "precios",
    "precios_para": "precios",
}

__all__ = list(_PEREZOSOS)


def __getattr__(nombre: str):
    modulo = _PEREZOSOS.get(nombre)
    if modulo is None:
        raise AttributeError(f"module {__name__!r} has no attribute {nombre!r}")
    from importlib import import_module

    return getattr(import_module(f".{modulo}", __name__), nombre)
