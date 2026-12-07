"""Contra qué se compara un periodo: los días cerrados contra el mismo tramo del periodo anterior (H107).

Hoy va a medias y no se compara contra un día completo: el 9 oct se compara 1-8 oct contra 1-8 sep, al
cierre de ayer.
"""

from datetime import date, timedelta

from djangom.fechas import restar_meses

from ._base import Periodo, limites_de, trimestre_de


def corte_comparable(p: Periodo, hoy: date | None = None) -> date | None:
    """El último día cerrado del periodo: su fin, o ayer si el periodo sigue corriendo (hoy va a medias).
    None si no tiene ninguno: está por venir o empezó hoy."""
    hoy = hoy or p.referencia
    corte = min(p.hasta, hoy - timedelta(days=1))
    return corte if corte >= p.desde else None


def periodo_anterior(p: Periodo, hoy: date | None = None) -> Periodo | None:
    """Contra qué se compara el periodo, o None si no hay con qué (por venir, empezó hoy o sin inicio).

    Un mes (elegido o tecleado del 1 al último día, N24) se compara con el mes anterior; un trimestre, con el
    trimestre anterior; un año, con el año calendario anterior; un rango, con los mismos días inmediatamente
    antes. Si el periodo sigue corriendo, solo cuentan sus días cerrados: el 9 de octubre, del 1 al 8 de
    octubre contra del 1 al 8 de septiembre. El día de corte se lleva con `restar_meses`: el 30 de marzo
    contra el 28 de febrero.
    """
    corte = corte_comparable(p, hoy)
    if corte is None or p.abierto == "hasta":
        return None
    try:
        if p.modo == "trimestre" or p.es_mes or p.es_anio:
            if p.modo == "trimestre":
                meses, inicio = 3, restar_meses(p.desde, 3)
                completo = p._derivar("trimestre", *limites_de("trimestre", inicio.year, trimestre_de(inicio)))
            elif p.es_mes:
                meses, inicio = 1, restar_meses(p.desde, 1)
                completo = p._derivar("mes", *limites_de("mes", inicio.year, inicio.month))
            else:
                meses = 12
                completo = p._derivar("anio", *limites_de("anio", p.desde.year - 1))
            if corte == p.hasta:
                return completo
            return p._derivar("rango", completo.desde, min(restar_meses(corte, meses), completo.hasta))
        hasta = p.desde - timedelta(days=1)
        return p._derivar("rango", hasta - timedelta(days=(corte - p.desde).days), hasta)
    except (OverflowError, ValueError):  # cinturón: periodo_de ya acota las fechas a un rango sano
        return None
