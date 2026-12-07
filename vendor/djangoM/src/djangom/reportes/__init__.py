"""Reportes declarados en Python: cada uno sale, con los mismos filtros y permisos, en pantalla, Excel, PDF y por acción.

Estado: en incubación. App de Django (`djangom.reportes`, label `djangom_reportes`), sin modelos.
Forma común sacada de coebsa (reportes con catálogo y filtros), cimejal (un resultado, varias salidas) y Creativo
(comparativo de días cerrados en los indicadores).

    # reportes.py de cualquier app instalada: se carga solo en ready()
    from djangom.reportes import Columna, Grafica, Reporte, registrar

    @registrar
    class VentasDelMes(Reporte):
        clave = "ventas-mes"
        titulo = "Ventas del mes"
        modulo = "ventas"                     # permiso: "ventas.ver", salvo que `permiso` diga otro
        comparar = True                       # contra los días cerrados del periodo anterior
        filtros = {"canal": forms.ChoiceField(label="Canal", required=False, choices=CANALES)}
        columnas = (Columna("folio", "Folio"), Columna("total", "Total", "dinero"))

        def filas(self, ctx):
            qs = permisos.visibles(ctx.usuario, Venta).filter(fecha__range=(ctx.periodo.desde, ctx.periodo.hasta))
            return qs.filter(canal=ctx.filtros["canal"]) if ctx.filtros["canal"] else qs

        def indicadores(self, ctx):
            return [ctx.indicador("total", "Vendido", lambda c: sum(f.total for f in c.filas()), formato="dinero")]

        def grafica(self, ctx):
            return Grafica("Por canal", [("Tienda", 12), ("Web", 5)], tipo="barras")

Permisos: toda salida pide `reportes.ver` (entrar a la sección y a sus acciones) y además el permiso del reporte.
El alcance por fila lo pone `filas` con `ctx.usuario`: la misma función alimenta las cuatro salidas.

Filtros: campos de `django.forms`, que validan igual en pantalla y en las acciones. `Reporte.campos(usuario)` los da
por usuario (un `ModelChoiceField` sobre `permisos.visibles`). Un campo obligatorio sin valor usa su `initial`.

Lo reutilizable en una interfaz propia está en `servicios`: `contexto_de` (permiso y filtros; lanza `FiltrosInvalidos`),
`formulario_de`, `correr`, `tablas` y `exportar`. Las vistas y plantillas de aquí son de referencia.

Ajustes (`DJANGOM`): REPORTES_NOMBRE («Reportes»), REPORTES_POR_PAGINA (50) y REPORTES_ACCION_MAX_FILAS (5000: filas
de un archivo por `reportes.exportar`, que viaja en base64 dentro de la respuesta). El tope de un archivo descargado
es el de `djangom.exportar`. Excel y PDF piden los extras `excel` y `pdf`.
"""

from djangom.exportar import Columna

from .filtros import Contexto, FiltrosInvalidos
from .indicadores import Grafica, Indicador, cambio_relativo
from .nucleo import Reporte, ReporteDesconocido, obtener, registrar, todos, visibles

__all__ = [
    "Columna",
    "Contexto",
    "FiltrosInvalidos",
    "Grafica",
    "Indicador",
    "Reporte",
    "ReporteDesconocido",
    "cambio_relativo",
    "obtener",
    "registrar",
    "todos",
    "visibles",
]
