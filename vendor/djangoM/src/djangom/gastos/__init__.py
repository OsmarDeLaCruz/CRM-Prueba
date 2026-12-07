"""Gastos: gastos de empleados y de operación con comprobante, aprobación y reembolso.

Estado: en incubación (docs/dominio.md). Sin origen ni uso real todavía.

App de Django (`djangom.gastos`, label `djangom_gastos`):

    INSTALLED_APPS = [..., "djangom.organizacion", "djangom.permisos", "djangom.auditoria", "djangom.folios",
                      "djangom.periodo", "djangom.exportar", "djangom.acciones", "djangom.contactos",
                      "djangom.adjuntos", "djangom.gastos"]
    urlpatterns = [path("gastos/", include("djangom.gastos.urls")), ...]
    DJANGOM = {"ADJUNTOS_EXTENSIONES": ["pdf", "xml", "jpg", "png"]}     # con «xml» se guarda el XML del CFDI

    from djangom.gastos import calculo, consultas, servicios
    categoria = servicios.crear_categoria(jefa, {"nombre": "Viáticos", "tope": "5000"})
    gasto = servicios.crear(ana, {"categoria": categoria, "concepto": "Taxi", "fecha": hoy, "importe": "116"})
    servicios.adjuntar_comprobante(gasto, ana, archivo)
    servicios.enviar(gasto, ana)
    servicios.aprobar(gasto, jefa)
    servicios.reembolsar(gasto, jefa, "SPEI 123")
    consultas.por(qs, "categoria")                 # también "persona" y "mes"

Con un XML (`crear(..., xml=archivo)`) el CFDI manda sobre lo capturado: importes, fecha, moneda y UUID. Lo lee
`djangom.compras.cfdi_recibido.leer`, que rechaza DOCTYPE y entidades. No pide `djangom.compras` en INSTALLED_APPS: ese
lector no toca modelos.

Estados: borrador → enviado → aprobado → reembolsado; enviado → rechazado (con motivo) → borrador; cancelado (con motivo)
desde cualquiera menos reembolsado. Solo el borrador se edita. Tabla en `models.TRANSICIONES`.

Reglas: quien lo hizo o lo capturó no lo aprueba ni lo rechaza. Sin rebasar el tope de su categoría (en pesos, por gasto) y
con comprobante si la categoría lo exige, o no se envía. Un UUID vive en un solo gasto no cancelado, en toda la base: una
misma factura no se cobra en dos razones sociales. Tampoco vive a la vez en otro módulo que guarde UUID, como las facturas
de `djangom.compras`, dentro de la misma organización (`djangom.uuid_fiscal`; el módulo funciona sin compras).

Reembolso: `reembolsar` crea en su transacción la fila de `djangom.pagos` a nombre de quien hizo el gasto y la liga en
`Gasto.pago`; ese dinero aparece en la caja. Se reembolsa el total, o no se reembolsa. Revertir ese pago, desde aquí
(`gastos.revertir_reembolso`) o desde pagos, regresa el gasto a aprobado. Sacar dinero pide además «pagos.administrar».
Los reembolsados de antes de esta liga se quedan como histórico, con su referencia y sin `pago`: no se sabe si ese dinero
salió de la caja o por qué monto real, y una migración no lo inventa.

Los comprobantes son `djangom.adjuntos` sobre el gasto, y se suben, quitan y descargan por este módulo. No poner
«djangom_gastos.gasto» en ADJUNTOS_MODELOS: las pantallas de adjuntos dejarían cambiar el comprobante de un gasto aprobado.

Permisos, módulo «gastos»: ver (los suyos), editar (capturar y mover los suyos) y administrar (ver todos, aprobar, rechazar,
reembolsar (también con «pagos.administrar»), capturar por otro y las categorías). Lo ajeno responde 404.

Ajustes (`DJANGOM`):
- GASTOS_NOMBRE: el nombre del módulo en el menú («Gastos»).
- GASTOS_SERIE («gastos») y GASTOS_PREFIJO («GTO-»): la serie de los folios.
- GASTOS_FISCAL: la configuración fiscal de un gasto cuya categoría no trae la suya (IVA 16 %).
- GASTOS_REDONDEO: «partida» o «documento» («partida»).
- GASTOS_RFC_EMPRESA: el receptor de los CFDI; sin él, el RFC de la organización, COMPRAS_RFC_EMPRESA o el del emisor de
  documentos.
- GASTOS_POR_PAGINA: filas por página de los listados (50).
- PLANTILLA_BASE: el marco de las páginas.
"""

_API = ("CategoriaGasto", "Estado", "FormaPagoGasto", "Gasto")

__all__ = list(_API)


def __getattr__(nombre: str):
    if nombre in _API:
        from . import models

        return getattr(models, nombre)
    raise AttributeError(f"module {__name__!r} has no attribute {nombre!r}")
