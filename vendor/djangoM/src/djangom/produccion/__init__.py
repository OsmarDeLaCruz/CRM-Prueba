"""Producción: lista de materiales por producto y órdenes que consumen inventario y dan de alta el producto al costo real.

Estado: en incubación (docs/dominio.md). Toma reglas ya probadas de dos CRM en uso (la orden con folio propio que nace
de un pedido, el costo real que se conoce al regresar, el material por renglón que no se borra y libera su apartado). Sin
MRP, capacidad, rutas por centro de trabajo, subcontratación ni listas anidadas: un componente que a su vez se fabrica se
consume de inventario ya terminado, con su propia orden.

App de Django (`djangom.produccion`, label `djangom_produccion`). Necesita djangom.catalogo, djangom.inventario,
djangom.ventas (la FK a la venta de origen va de aquí hacia allá; ventas no sabe de producción), djangom.organizacion,
djangom.documentos, djangom.folios, djangom.tablero y djangom.acciones.

    INSTALLED_APPS = [..., "djangom.inventario", "djangom.tablero", "djangom.ventas", "djangom.produccion"]
    urlpatterns = [path("produccion/", include("djangom.produccion.urls")), ...]

    from djangom.produccion import consultas, servicios
    lista = servicios.crear_lista(usuario, producto, [DatosComponente(lamina, Decimal("2"), Decimal("5"))])
    servicios.publicar_lista(lista, usuario)
    orden = servicios.crear_orden(usuario, producto, Decimal("10"), fecha_compromiso=dia)
    servicios.liberar(orden, usuario)                       # congela la lista en los materiales de la orden
    consultas.faltantes(orden)                              # contra existencias y reservas del almacén
    servicios.reservar_materiales(orden, usuario)
    servicios.consumir(orden, usuario, [DatosConsumo(material, Decimal("8"))])
    servicios.registrar_avance(orden, usuario, Decimal("4"))
    consultas.costos_de(orden).variacion

Reglas:

- **Lista**: borrador → vigente → retirada. Una sola vigente por producto. La que ya usó una orden no se edita: se
  versiona con `nueva_version`.
- **Orden**: borrador → liberada → en proceso → terminada; cualquiera puede acabar cancelada. `etapa` es aparte: la
  columna del tablero, configurable, y no cambia las reglas de inventario.
- **Consumo**: cada renglón es una salida de `djangom.inventario` con la orden como referencia, así que toma primero lo
  apartado por ella. El consumo normal llega hasta lo requerido; lo de más se registra como merma real.
- **Costo**: lo real es lo que costaron las salidas. Cada avance absorbe lo que le toca (`costos.absorber`) y entra a ese
  costo; el avance final absorbe todo lo que quede. Solo materiales: mano de obra e indirectos no se cargan aquí.
- **Cancelar**: revierte avances y consumos con renglones nuevos del libro, libera reservas y deja la orden con su
  historia. Si el producto ya salió, la reversa no alcanza y la cancelación entera se rechaza.

Eventos de automatización: `produccion.*`, ver `acciones.py`.

Permisos, módulo «produccion»: ver; editar (órdenes, reservar, consumir, avances, terminar, listas en borrador) y
administrar (publicar o retirar listas, etapas, cancelar y revertir, que cambian el valor del inventario).

Ajustes (`DJANGOM`): PRODUCCION_NOMBRE («Producción»), PRODUCCION_SERIE («produccion»), PRODUCCION_PREFIJO («OP-»),
PRODUCCION_ALCANCE_POR_RESPONSABLE (False), PRODUCCION_SECCION_VENTA (True), PRODUCCION_TABLERO_LIMITE (20),
PRODUCCION_POR_PAGINA (50), PLANTILLA_BASE.
"""

_API = ("AvanceProduccion", "ComponenteLista", "ConsumoMaterial", "Etapa", "ListaMateriales", "MaterialOrden",
        "OrdenProduccion")  # fmt: skip

__all__ = list(_API)


def __getattr__(nombre: str):
    if nombre in _API:
        from . import models

        return getattr(models, nombre)
    raise AttributeError(f"module {__name__!r} has no attribute {nombre!r}")
