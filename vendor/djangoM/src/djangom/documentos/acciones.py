"""Acciones de documentos: ninguna, a propósito.

documentos solo guarda las piezas que comparten ventas, compras y pagos; no tiene pantallas que escriban ni un envío
por correo propio. Lo que una persona hace con un documento (guardar, enviar, cancelar) son las acciones de ese
módulo, que usan estas piezas dentro de su transacción.
"""

SIN_ACCION = {
    "texto_fiscal": "cálculo interno: la captura de ventas y compras lo aplica al guardar el borrador",
    "aplicar_montos": "cálculo interno: escribe en memoria los montos del documento antes de guardarlo",
    "limites_fecha": "regla de validación de la fecha: la repiten las acciones de ventas y compras al guardar",
    "folio": (
        "interno: lo toma ventas o compras dentro de la transacción del documento; como acción suelta "
        "gastaría un número que ningún documento lleva"
    ),
    "llamar_inventario": "adaptador interno: traduce errores de inventario dentro de la transacción de un documento",
}
