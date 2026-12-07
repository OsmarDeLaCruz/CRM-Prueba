"""Gráficas en SVG generadas en el servidor, con escala modular del eje y paleta configurable.

    from djangom.graficas import adaptable, columnas, LIENZOS_ANCHOS

    svg = adaptable("anchos", [(a, columnas(meses, titulo="Ventas", ancho=a)) for a in LIENZOS_ANCHOS])

Tipos: `columnas`, `barras`, `embudo`, `divergente`, `apilada`, `semaforo` (en `svg`) y `lineas` (en `lineas`).

Para que `adaptable` muestre un solo lienzo, la app va en INSTALLED_APPS (`djangom.graficas`) y la página carga
`{% static "djangom/graficas/graficas.css" %}`. Los colores se cambian con `DJANGOM["GRAFICAS_TEMA"]` (ver `tema`).
"""

from .escala import escala_eje
from .lineas import Serie, lineas
from .svg import (
    LETRA_MINIMA,
    LIENZO_ANGOSTO,
    LIENZOS_ANCHOS,
    LIENZOS_MEDIOS,
    PANEL_MINIMO,
    Celda,
    Fila,
    Tramo,
    adaptable,
    ancho_texto,
    apilada,
    barras,
    columnas,
    divergente,
    embudo,
    glifo,
    numero,
    recortar,
    semaforo,
)
from .tema import EstadoSemaforo, Tema, tema_actual

__all__ = [
    "LETRA_MINIMA",
    "LIENZO_ANGOSTO",
    "LIENZOS_ANCHOS",
    "LIENZOS_MEDIOS",
    "PANEL_MINIMO",
    "Celda",
    "EstadoSemaforo",
    "Fila",
    "Serie",
    "Tema",
    "Tramo",
    "adaptable",
    "ancho_texto",
    "apilada",
    "barras",
    "columnas",
    "divergente",
    "embudo",
    "escala_eje",
    "glifo",
    "lineas",
    "numero",
    "recortar",
    "semaforo",
    "tema_actual",
]
