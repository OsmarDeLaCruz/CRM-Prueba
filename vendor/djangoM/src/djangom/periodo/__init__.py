"""Filtro de periodo: un mes, un trimestre, un año, un rango de fechas (también abierto) o un atajo de calendario.

Regla de Chamba: nunca ventanas que se mueven solas («últimos 90 días», «3/6/12 meses»). Los atajos son
periodos de calendario concretos (este mes, mes pasado, este año, año pasado).

Une los dos filtros probados en producción: el de cimejal (trimestre, navegación, barra, tope de rango,
parámetros que viajan) y el de Creativo (prefijo, rangos abiertos, avisos de fecha ignorada, textos para
el texto corrido, comparativo con días cerrados).

    periodo = periodo_de(request.GET, hoy)                 # nunca falla; periodo.aviso dice qué se ignoró
    {% include "djangom/periodo/barra.html" %}            # con `periodo` en el contexto
    anterior = periodo_anterior(periodo)                  # contra qué se compara

Para las plantillas, `djangom.periodo` va en INSTALLED_APPS. Límites en `settings.DJANGOM`: `PERIODO_ANIO_MIN`,
`PERIODO_ANIOS_ADELANTE`, `PERIODO_MAX_ANIOS_RANGO` (ver `_limites`).
"""

from ._barra import BarraPeriodo, FilaMenu, barra_periodo
from ._base import (
    ATAJOS,
    CLAVES_PERIODO,
    MODOS,
    Opcion,
    OpcionesPeriodo,
    Periodo,
    PeriodoInvalido,
    meses_del_trimestre,
    periodo_anio,
    periodo_atajo,
    periodo_mes,
    periodo_rango,
    periodo_trimestre,
    trimestre_de,
)
from ._comparacion import corte_comparable, periodo_anterior
from ._lectura import otros_parametros, periodo_de, periodo_y_aviso
from ._limites import limites

__all__ = [
    "ATAJOS",
    "CLAVES_PERIODO",
    "MODOS",
    "BarraPeriodo",
    "FilaMenu",
    "Opcion",
    "OpcionesPeriodo",
    "Periodo",
    "PeriodoInvalido",
    "barra_periodo",
    "corte_comparable",
    "limites",
    "meses_del_trimestre",
    "otros_parametros",
    "periodo_anio",
    "periodo_anterior",
    "periodo_atajo",
    "periodo_de",
    "periodo_mes",
    "periodo_rango",
    "periodo_trimestre",
    "periodo_y_aviso",
    "trimestre_de",
]
