"""Compras: orden de compra → recepción (entrada a inventario) → factura del proveedor (con lectura de su XML CFDI) →
pago (con djangom.pagos), con cuentas por pagar y su interfaz.

Estado: en incubación (docs/dominio.md). Sin uso real todavía. Sigue el molde de djangom.ventas (estados con tabla
TRANSICIONES, partidas que congelan los datos del producto, totales solo por djangom.impuestos, folio con
djangom.folios, adaptador de inventario opcional, PDF y correo) y reutiliza de ahí lo que sirve igual.

App de Django (`djangom.compras`, label `djangom_compras`). Depende de djangom.contactos (proveedores), djangom.catalogo,
djangom.impuestos, djangom.folios, djangom.auditoria, djangom.permisos, djangom.pagos (y por él djangom.ventas),
djangom.ui, djangom.web y djangom.periodo; usa djangom.exportar (Excel y PDF), djangom.adjuntos (XML y PDF de la
factura) y djangom.inventario si están instalados.

    INSTALLED_APPS = [..., "djangom.documentos", "djangom.ventas", "djangom.pagos", "djangom.compras"]
    urlpatterns = [..., path("compras/", include("djangom.compras.urls"))]
    DJANGOM = {"COMPRAS_RFC_EMPRESA": "…",                              # el receptor de los CFDI que se registran
               "ADJUNTOS_MODELOS": [..., "djangom_compras.facturaproveedor"],
               "ADJUNTOS_EXTENSIONES": [..., "xml"]}                     # para guardar el XML como adjunto

    from djangom.compras import servicios as compras
    orden = compras.guardar_borrador(None, usuario, {"proveedor": p}, [compras.DatosPartida(producto=x, cantidad=10)])
    compras.enviar(orden, usuario)
    compras.recibir(orden, usuario, {partida.pk: Decimal("4")})       # entrada a inventario al costo de la partida
    factura = compras.registrar_factura(usuario, {"proveedor": p}, ordenes=[orden], xml=archivo)
    compras.pagar_factura(factura, usuario, "1160.00", forma_pago="03")

Estados de la orden (`models.Estado`): borrador → enviada → recibida en parte → recibida; cancelada con motivo desde
cualquiera que no esté recibida y sin recepciones vigentes. Una enviada sin recepciones vuelve a borrador. Solo el
borrador se edita. Recibir más de lo que falta de una partida es un error.

Inventario: con djangom.inventario instalado (y COMPRAS_INVENTARIO no False), cada partida inventariable recibida entra
al almacén de la recepción (o el de la orden, o el por defecto) al costo de la partida menos su descuento, en pesos por
el tipo de cambio de la orden: el costo promedio lo recalcula el inventario. Revertir una recepción revierte sus
entradas. Adaptador: `djangom.compras.inventario`.

Pagos: la factura del proveedor es un documento genérico de djangom.pagos (fuente registrada en ready()); lo pagado,
el saldo y la antigüedad de cuentas por pagar (`pagos.antiguedad(…, direccion="pago")`) salen de ahí. El estado de la
factura (por pagar, pagada en parte, pagada) es el reflejo de ese saldo: ver `facturas`.

Permisos: módulo «compras» (ver, editar, administrar) registrado en ready(). Con COMPRAS_ALCANCE_POR_COMPRADOR = True,
quien no administra compras ve solo sus órdenes (comprador = él). Pagar pide además «pagos.administrar». Registra la
sección «Compras» en el detalle del contacto (djangom.contactos.secciones).

Ajustes (`DJANGOM`): COMPRAS_NOMBRE («Compras»), COMPRAS_ALCANCE_POR_COMPRADOR (False), COMPRAS_POR_PAGINA (50),
COMPRAS_MAX_PARTIDAS (200), COMPRAS_REDONDEO («partida»), COMPRAS_FISCAL_LIBRE (IVA 16 % para la partida sin producto),
COMPRAS_UNIDAD_LIBRE («H87»), COMPRAS_SERIE («compras»), COMPRAS_PREFIJO («OC-»), COMPRAS_INVENTARIO (True),
COMPRAS_RFC_EMPRESA (si falta, el RFC de VENTAS_EMISOR), COMPRAS_TOLERANCIA («1.00»: diferencia aceptada entre la factura
y lo recibido), COMPRAS_XML_MAX_KB (1024), COMPRAS_CORREO_REMITENTE (DEFAULT_FROM_EMAIL), PLANTILLA_BASE.
"""

_PEREZOSOS = {
    "Estado": "models",
    "EstadoFactura": "models",
    "FacturaProveedor": "models",
    "OrdenCompra": "models",
    "PartidaCompra": "models",
    "PartidaRecepcion": "models",
    "Recepcion": "models",
}

__all__ = list(_PEREZOSOS)


def __getattr__(nombre: str):
    modulo = _PEREZOSOS.get(nombre)
    if modulo is None:
        raise AttributeError(f"module {__name__!r} has no attribute {nombre!r}")
    from importlib import import_module

    return getattr(import_module(f".{modulo}", __name__), nombre)
