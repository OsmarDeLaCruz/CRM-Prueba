"""Punto de venta: cobrar en mostrador sobre ventas, inventario y pagos, con caja, turno y corte.

Estado: en incubación (docs/dominio.md). Módulo nuevo, sin código previo ni uso real todavía.

No duplica ninguna tabla: la venta y su entrega son de djangom.ventas, la salida es de djangom.inventario y todo peso
cobrado o devuelto es una fila de `djangom.pagos.Pago`. Aquí viven la caja, el turno, los movimientos de efectivo que no
son cobros y las ligas: `VentaMostrador` (qué venta se hizo en qué turno) y `ReciboTurno` (qué recibo de pagos cae en qué
turno). Ninguna de las dos guarda montos cobrados; el corte los suma de `Pago` por esa liga (ver `corte`).

App de Django (`djangom.pos`, label `djangom_pos`). Depende de djangom.ventas, djangom.inventario, djangom.pagos,
djangom.catalogo, djangom.contactos, djangom.documentos, djangom.folios, djangom.auditoria, djangom.permisos,
djangom.organizacion, djangom.periodo, djangom.exportar (Excel y PDF, extras `excel` y `pdf`) y djangom.acciones.

    INSTALLED_APPS = [..., "djangom.inventario", "djangom.ventas", "djangom.pagos", "djangom.pos"]
    urlpatterns = [..., path("pos/", include("djangom.pos.urls"))]

    from djangom.pos import servicios as pos
    caja = pos.guardar_caja(usuario, {"nombre": "Caja 1", "almacen": almacen, "lista": lista, "cliente": publico})
    turno = pos.abrir_turno(caja, usuario, fondo="500")
    hecha = pos.vender(turno, usuario, [pos.Linea(producto, Decimal("2"))], [pos.Recibido("01", "1000")], clave=uuid4())
    pos.cancelar_venta(hecha, usuario, "Se capturó mal")    # en su turno abierto: reversos de los módulos dueños
    pos.cerrar_turno(turno, usuario, {"01": "1200.00"})     # esperado contra contado; ya no cambia

Reglas:

- `vender` hace venta, entrega, salida y cobros en una transacción, por los servicios públicos de cada módulo, y es
  idempotente por `clave`: el mismo envío devuelve la venta hecha; la misma clave con otro contenido es un error.
- Una caja tiene a lo más un turno abierto (restricción de la base). Un turno cerrado no recibe ventas, movimientos ni
  reversos, y su corte no cambia.
- Cancelar es del turno abierto donde se vendió: revierte cada recibo. Devolver se hace desde el turno abierto de la
  misma caja, aunque la venta sea de un turno ya cerrado: la entrega se revierte, la venta se cancela y el dinero sale
  como devolución en el turno abierto. El turno cerrado sigue mostrando esa venta como vendida.
- Ninguna salida de dinero (cancelar, devolver toda o por partes, retirar) saca más efectivo del que debe haber en la caja.
  Una caja inactiva no vende, pero con su turno abierto se puede devolver y cerrar, para poder cuadrarla.
- Un reverso hecho desde `pagos`, que no conoce a `pos`, se lee por `Pago.revierte`: con el turno abierto cuenta en su
  corte y al cerrar queda ligado. Con el turno ya cerrado, ni su corte ni su arqueo cambian: sale en
  `consultas.ajustes_fuera_de_turno`. Cancelar o devolver esa venta ya no revierte ni saca ese dinero otra vez.
- `devolver_parcial` regresa líneas y cantidades: nota de crédito en `djangom.ventas`, entrada de lo devuelto si el producto
  se inventaría y reembolso por `pagos` en el turno abierto de la misma caja. Solo sale lo que la nota deje pagado de más:
  lo que `pagos` ya revirtió no sale otra vez. Una venta con devoluciones parciales ya no se cancela ni se devuelve entera:
  lo que queda se devuelve por partes. Acreditada toda, queda como devuelta. Esa nota no se cancela: si fue un error, se
  vuelve a vender.
- No genera CFDI ni factura global: `consultas.ventas_de(no_facturadas=True)` da el insumo y `marcar_facturadas` guarda
  la referencia que devuelva el módulo que timbre.

Ajustes (`DJANGOM`): POS_NOMBRE («Punto de venta»), POS_CLIENTE_MOSTRADOR (pk del contacto para las cajas sin cliente
propio), POS_FORMAS (["01", "04", "28", "03"]), POS_FORMA_EFECTIVO («01»), POS_SERIE_TURNOS («turnos_caja»),
POS_PREFIJO_TURNOS («TUR-»), POS_POR_PAGINA (50), PLANTILLA_BASE. Ticket con DOCUMENTOS_EMISOR, como todo documento.
"""
