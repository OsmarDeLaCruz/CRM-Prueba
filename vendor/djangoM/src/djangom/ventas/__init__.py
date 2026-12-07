"""Ventas: cotización → pedido → entrega (→ facturación, cuando exista `cfdi`), con partidas que congelan precio,
costo y datos fiscales, totales calculados solo por djangom.impuestos, PDF, envío por correo y su interfaz completa.

Estado: en incubación (docs/dominio.md). Sin uso real todavía con este esquema. Toma reglas probadas de Creativo
(Pedido, PartidaPedido, Cotizacion, CambioEstatus y sus servicios); cada una lleva su hallazgo donde se aplica.

App de Django (`djangom.ventas`, label `djangom_ventas`). Depende de djangom.contactos, djangom.catalogo,
djangom.impuestos, djangom.folios, djangom.auditoria, djangom.permisos, djangom.ui, djangom.web y djangom.periodo;
en las pantallas usa djangom.exportar (Excel y PDF, extras `excel` y `pdf`), djangom.actividades y djangom.adjuntos
si están instalados. djangom.inventario es opcional (ver «Inventario»).

    INSTALLED_APPS = [..., "djangom.contactos", "djangom.catalogo", "djangom.folios", "djangom.documentos", "djangom.ventas"]
    urlpatterns = [..., path("ventas/", include("djangom.ventas.urls"))]
    DJANGOM = {"CATALOGO_PERMISO_BUSCAR": "ventas.ver",          # quien vende busca en el catálogo
               "DOCUMENTOS_EMISOR": {"nombre": "…", "rfc": "…", "regimen": "601", "cp": "…", "direccion": "…"}}

    from djangom.ventas import servicios as ventas
    venta = ventas.guardar_borrador(None, usuario, {"cliente": cliente}, [ventas.DatosPartida(producto=p, cantidad=2)])
    ventas.enviar(venta, usuario)
    ventas.aceptar(venta, usuario)                     # pedido: folio de pedido y reserva de inventario
    ventas.registrar_entrega(venta, usuario, {partida.pk: Decimal("1")})

Estados (`models.Estado`): borrador → enviada → aceptada (el pedido) → entrega parcial → entregada; cancelada con
motivo desde cualquiera que no esté entregada. Un borrador también se acepta directo (el pedido de mostrador, sin
cotización que enviar) y una enviada vuelve a borrador para corregirla. Solo el borrador se edita. La tabla de
transiciones vive en `models.TRANSICIONES`; `servicios` lanza `TransicionInvalida` (ValidationError) con el motivo.

Folios: dos, a propósito. `folio` (serie VENTAS_SERIE_COTIZACION, «cotizaciones») se toma al dar de alta y
`folio_pedido` (serie VENTAS_SERIE_PEDIDO, «pedidos») al aceptarla. Las cotizaciones que no se cierran son la mayoría:
con una sola serie, los pedidos saldrían salteados y el cliente que lleva la cuenta de sus pedidos preguntaría por los
huecos. Las dos se piden con djangom.folios.siguiente dentro de la transacción del cambio: sin huecos ante un
rollback. Si la serie no existe ni está en FOLIOS_SERIES, se crea con el prefijo de VENTAS_PREFIJO_COTIZACION
(«COT-») o VENTAS_PREFIJO_PEDIDO («PED-»).

Dinero: subtotal, descuento, traslados, retenciones y total de la venta y de cada partida los escribe solo
`servicios.recalcular`, con djangom.impuestos.calcular (redondeo VENTAS_REDONDEO, «partida»). El descuento es por
partida, en porcentaje. La plantilla y el JS no calculan nada: la captura pide el recálculo al servidor
(`djangom_ventas:calcular`).

Pagos (punto de enganche): el saldo NO vive aquí. djangom.pagos tendrá su única tabla de pagos con una FK a Venta y
calculará `saldo = venta.total − sus pagos`; ventas solo garantiza que `total` es el monto a cobrar y que no cambia
una vez enviada. Ventas no importa nada de pagos.

Notas de crédito (`notas`, cálculo en `calculo_nota`): acreditan una parte de un pedido por líneas y cantidades, con
folio de la serie VENTAS_SERIE_NOTAS («NC-») e impuestos prorrateados. `total` no cambia: el saldo de djangom.pagos resta
las notas vigentes, y lo que quede pagado de más se devuelve por pagos (`pagos.registrar_devolucion`). No se puede
acreditar más de lo vendido por línea, tampoco a la vez: `emitir` trabaja con la venta bloqueada. Con notas vigentes la
venta no se cancela ni se revierten sus entregas. Lo acreditado cubre primero lo que falta entregar y, por defecto, solo
regresa lo que pase de eso; lo que regresa entra al almacén de su entrega si el producto se inventaría. No timbra: `estado_fiscal` queda «por timbrar» para que un futuro `cfdi` emita el egreso y llame a
`notas.marcar_timbrada`. shortcut: solo por cantidades, sin bonificación por monto; agregarla cuando un cliente la pida.

Inventario: si `djangom.inventario` está instalado (y VENTAS_INVENTARIO no es False), aceptar reserva lo pendiente de
cada producto inventariable, cada entrega da su salida y cancelar libera; revertir una entrega revierte sus salidas.
Sin él, ventas funciona igual y nada de eso pasa. El adaptador es `djangom.ventas.inventario`.

Permisos: módulo «ventas» (ver, editar, administrar) registrado en ready(). Con
VENTAS_ALCANCE_POR_VENDEDOR = True, quien no administra ventas ve solo las suyas (vendedor = él). Registra la sección
«Ventas» en el detalle del contacto (djangom.contactos.secciones).

Ajustes (`DJANGOM`): VENTAS_NOMBRE («Ventas»), VENTAS_ALCANCE_POR_VENDEDOR (False), VENTAS_POR_PAGINA (50),
VENTAS_VIGENCIA_DIAS (15), VENTAS_MAX_PARTIDAS (200), VENTAS_REDONDEO («partida»), VENTAS_FISCAL_LIBRE (IVA 16 % para
la partida sin producto), VENTAS_UNIDAD_LIBRE («H87»), VENTAS_SERIE_COTIZACION, VENTAS_SERIE_PEDIDO,
VENTAS_PREFIJO_COTIZACION, VENTAS_PREFIJO_PEDIDO, VENTAS_SERIE_NOTAS, VENTAS_PREFIJO_NOTAS, DOCUMENTOS_EMISOR (datos del encabezado del PDF; VENTAS_EMISOR sigue valiendo, ver djangom.documentos), VENTAS_INVENTARIO
(True), VENTAS_CORREO_REMITENTE (DEFAULT_FROM_EMAIL), PLANTILLA_BASE.
"""

_PEREZOSOS = {
    "Entrega": "models",
    "Estado": "models",
    "EstadoFiscalNota": "models",
    "EstadoNota": "models",
    "NotaCredito": "models",
    "PartidaEntrega": "models",
    "PartidaNota": "models",
    "PartidaVenta": "models",
    "Venta": "models",
}

__all__ = list(_PEREZOSOS)


def __getattr__(nombre: str):
    modulo = _PEREZOSOS.get(nombre)
    if modulo is None:
        raise AttributeError(f"module {__name__!r} has no attribute {nombre!r}")
    from importlib import import_module

    return getattr(import_module(f".{modulo}", __name__), nombre)
