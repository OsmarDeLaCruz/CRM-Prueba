"""Pagos: cobros a clientes y pagos a proveedores en una sola tabla que solo se inserta, con saldos de documentos y de
contactos, antigüedad de saldos, estado de cuenta, recibo en PDF, bandeja de cobranza y su interfaz.

Estado: en incubación (docs/dominio.md). Sin uso real todavía. Lo manda la regla de Chamba «pagos en una sola tabla» y
lo que costó no tenerla: en 2romano se repusieron 7 cobros por $166,356 que nunca dejaron fila en `payments` (el
anticipo vivía en una columna del pedido) y una corrección de abono era pisada por una copia vieja. Aquí todo peso que
entra o sale es una fila de `Pago`, la venta no guarda montos cobrados, una corrección es una fila de reverso (nunca un
UPDATE ni un DELETE: el modelo, el queryset y el admin lo impiden) y los saldos se calculan solo de esa tabla.

App de Django (`djangom.pagos`, label `djangom_pagos`). Depende de djangom.contactos, djangom.folios, djangom.auditoria, djangom.permisos, djangom.periodo, djangom.sat, djangom.ui y
djangom.web; en las pantallas usa djangom.exportar (Excel y PDF, extras `excel` y `pdf`) y djangom.graficas.
El recibo y el estado de cuenta en PDF (`recibos.py`) exigen djangom.documentos en INSTALLED_APPS: sus plantillas
incluyen `djangom/documentos/_emisor_pdf.html`, que sin la app no se encuentra (TemplateDoesNotExist, un 500 al pedir
el PDF; MaxiFum, 2026-11-15). El código de documentos (folio, importe con letra, CSS del PDF) se importa aunque la app
falte; el check `djangom_pagos.W001` avisa. Además, el PDF pide el extra `pdf` (WeasyPrint).
djangom.ventas es opcional: sin él, PAGOS_MODELO_VENTA apunta la FK `Pago.venta` al pedido del CRM (ver `destino`).

    INSTALLED_APPS = [..., "djangom.documentos", "djangom.ventas", "djangom.pagos"]
    urlpatterns = [..., path("pagos/", include("djangom.pagos.urls"))]

    from djangom.pagos import servicios as pagos
    recibo = pagos.registrar_cobro(cliente, "1500", documentos=[(pedido, "1000")], anticipo=True, forma_pago="03")
    pagos.saldo_de(pedido)                              # total − sus pagos
    pagos.aplicar_anticipo(recibo[-1], otro_pedido, "500", usuario)
    pagos.revertir(recibo[0], "Se capturó en el pedido equivocado", usuario)
    pagos.antiguedad(fecha_corte)                       # por vencer / 1-30 / 31-60 / 61-90 / más de 90
    pagos.estado_de_cuenta(cliente, periodo)            # saldo inicial, movimientos y saldo final
    pagos.registrar_pago_a_persona(usuario_x, "500", forma_pago="03")   # dinero a un usuario, no a un contacto

Modelo y signos: ver `models`. Reparto, concurrencia y reversos: ver `servicios`. De qué documentos sale el saldo y
de dónde el vencimiento (pedido + días de crédito): ver `fuentes`; compras registrará la suya con `registrar_fuente`.

Pago a una persona: `registrar_pago_a_persona`. Una fila «directo» con `persona` en vez de `contacto` (exactamente uno, por
restricción de base), en la misma tabla: gastos y comisiones lo piden en su transacción y ligan la fila. Se ve en la caja
(`saldos.filas_de_caja` y `corte_de_caja`, la pantalla `caja/`, su Excel y `pagos.caja`), no en saldos de contactos ni en
«Pagos a proveedores». Revertirlo avisa por `senales.por_revertir`: quien lo pidió pone su estado al día en la misma
transacción. No toca `djangom.pos`: el corte de un turno suma solo los recibos ligados a ese turno; un reembolso en efectivo
sacado del mostrador se captura además como retiro de caja.

Permisos: módulo «pagos». ver: bandeja, recibos, antigüedad y estados de cuenta. editar: registrar cobros y aplicar
anticipos. administrar: pagos a proveedores y a personas, la caja, devoluciones y reversos (sacan dinero o deshacen lo cobrado: van con
quien responde por la caja). Los documentos salen de permisos.visibles: una venta ajena («solo mis ventas») no aparece
en la bandeja y su cobro responde 404.

Enganches: la sección «Cobros» en el detalle de la venta y el filtro «Con saldo» del listado de ventas
(djangom.ventas.secciones), y la sección «Cuenta» en el detalle del contacto (djangom.contactos.secciones).

Ajustes (`DJANGOM`): PAGOS_NOMBRE («Cobranza»), PAGOS_SERIE_COBROS («cobros»), PAGOS_PREFIJO_COBROS («REC-»),
PAGOS_SERIE_PAGOS («pagos_proveedor»), PAGOS_PREFIJO_PAGOS («PAG-»), PAGOS_POR_PAGINA (50), PAGOS_EMISOR (encabezado
del recibo y del estado de cuenta; si falta, VENTAS_EMISOR), PLANTILLA_BASE, PAGOS_MODELO_VENTA («djangom_ventas.Venta»:
el modelo de la FK `Pago.venta`; se fija antes del primer migrate).
"""

_PEREZOSOS = {
    "Direccion": "models",
    "Pago": "models",
    "Tipo": "models",
}

__all__ = list(_PEREZOSOS)


def __getattr__(nombre: str):
    modulo = _PEREZOSOS.get(nombre)
    if modulo is None:
        raise AttributeError(f"module {__name__!r} has no attribute {nombre!r}")
    from importlib import import_module

    return getattr(import_module(f".{modulo}", __name__), nombre)
