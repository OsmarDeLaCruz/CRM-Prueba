"""Las 12 claves de reporte: título, grupo, descripción, filtros, permiso extra y la consulta que lo arma."""

from collections.abc import Callable
from dataclasses import dataclass

from djangom import permisos

from nucleo.alcance import ve_costos_de_compra

from . import consultas_operacion as op
from . import consultas_ventas as ve

GRUPOS = ("Ventas", "Inventario", "Operación", "Compras", "Finanzas")


@dataclass(frozen=True)
class Reporte:
    clave: str
    titulo: str
    grupo: str
    descripcion: str
    filtros: frozenset
    consulta: Callable
    permiso: str = ""  # además de reportes.ver (los de ventas piden «cotizaciones.ver»: Almacén no los ve)
    costos_de_compra: bool = False  # enseña lo que se paga al proveedor


def _f(*nombres):
    return frozenset(nombres)


REPORTES: tuple[Reporte, ...] = (
    Reporte("ventas", "Ventas", "Ventas", "Ventas del periodo con desglose por mes.",
            _f("periodo", "razon", "vendedor"), ve.ventas, "cotizaciones.ver"),
    Reporte("ventas-vendedor", "Ventas por vendedor", "Ventas",
            "Monto, operaciones, ticket promedio y utilidad real cuando está costeada.",
            _f("periodo", "razon", "vendedor"), ve.ventas_vendedor, "cotizaciones.ver"),
    Reporte("ventas-producto", "Ventas por producto, línea y marca", "Ventas",
            "Cantidades e importes vendidos agrupados como elijas.",
            _f("periodo", "razon", "vendedor", "agrupar"), ve.ventas_producto, "cotizaciones.ver"),
    Reporte("cotizado", "Cotizado del mes", "Ventas", "Cotizado contra cerrado, conversión y monto perdido con motivos.",
            _f("periodo", "razon", "vendedor"), ve.cotizado, "cotizaciones.ver"),
    Reporte("existencias", "Existencias mensual", "Inventario", "Para contabilidad: corte a fecha con costo unitario y total.",
            _f("corte", "razon"), op.existencias, "costos.ver"),
    Reporte("kardex", "Kardex por producto", "Inventario", "Entradas, salidas y existencia resultante de una clave.",
            _f("periodo", "clave", "razon"), op.kardex),
    Reporte("vencidos", "Apartados y préstamos vencidos", "Inventario",
            "Apartados y remisiones de préstamo o prueba fuera de fecha.", _f("razon"), op.vencidos),
    Reporte("ordenes-trabajo", "Órdenes de trabajo", "Operación",
            "Tiempos de ciclo, estado, tipo y retrasos contra la fecha compromiso.",
            _f("periodo", "razon", "tipo_ot"), op.ordenes_trabajo),
    Reporte("equipos-entregados", "Equipos entregados", "Operación", "Por cliente, marca y periodo, con acceso al acta.",
            _f("periodo", "razon"), op.equipos_entregados),
    Reporte("compras-proveedor", "Compras por proveedor", "Compras",
            "Monto comprado y tiempos de entrega reales contra prometidos.", _f("periodo", "razon"), op.compras_proveedor,
            costos_de_compra=True),
    Reporte("cobranza", "Cuentas por cobrar", "Finanzas",
            "Ventas pendientes de cobro. Seguimiento operativo; lo fiscal sigue en CONTPAQ.",
            _f("periodo", "razon", "vendedor"), ve.cobranza, "costos.ver"),
    Reporte("comisiones", "Comisiones por periodo", "Finanzas", "Base, porcentaje y monto de comisión por vendedor.",
            _f("periodo", "razon", "vendedor"), ve.comisiones, "comisiones.ver"),
)  # fmt: skip

POR_CLAVE = {r.clave: r for r in REPORTES}


def visible(usuario, reporte: Reporte) -> bool:
    if reporte.costos_de_compra and not ve_costos_de_compra(usuario):
        return False
    return not reporte.permiso or permisos.puede(usuario, reporte.permiso)
