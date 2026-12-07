"""A qué modelo apunta la FK `Pago.venta` (y `AcumuladoVenta.venta`): el pedido que se cobra por la vía rápida.

Ajuste `DJANGOM["PAGOS_MODELO_VENTA"]`, por defecto «djangom_ventas.Venta». Un CRM con su propio pedido y sin
djangom.ventas lo apunta a su modelo («crm.Pedido») y registra su `Fuente` con `campo_pago="venta"` (y, si quiere el
acumulado, `acumulado="acumulado_cobros"`): conserva PROTECT, el JOIN de la bandeja y el acumulado sin instalar ventas ni
catálogo. Creativo y hatch-crm escribieron su propia tabla de pagos porque esta FK era fija (auditoría T2-01, 2026-11-08).

Se fija antes del primer `migrate` y no se cambia después: la columna `venta_id` guarda pks del modelo elegido. Vive
aparte de `models` porque las migraciones lo leen y no deben importar modelos.
"""

from django.db import migrations

from djangom.conf import ajuste

VENTAS = "djangom_ventas.Venta"


def modelo_venta() -> str:
    return ajuste("PAGOS_MODELO_VENTA", VENTAS)


def con_ventas() -> bool:
    return modelo_venta().lower() == VENTAS.lower()


def dependencia_de_ventas(migracion: str):
    """La dependencia de una migración de pagos sobre el modelo de `Pago.venta`: la misma de siempre con djangom.ventas
    (el grafo de un proyecto ya migrado no cambia) o la primera migración de la app del modelo propio."""
    if con_ventas():
        return ("djangom_ventas", migracion)
    return migrations.swappable_dependency(modelo_venta())
