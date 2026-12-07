"""Escala modular del eje (regla de Chamba).

El paso sale del máximo visible, escalera 1-2.5-5 × 10^n, para dibujar de 3 a 6 líneas contando la del 0.
Nunca un paso fijo: con uno fijo, una gráfica en millones iba de 100 mil en 100 mil y no se leía.
"""

import math


def escala_eje(maximo: float, lineas_min: int = 3, lineas_max: int = 6, entero: bool = True) -> tuple[float, int]:
    """(paso, intervalos) con la escalera 1-2.5-5 × 10^n.

    Las líneas que se dibujan son los intervalos más la del 0, y quedan entre `lineas_min` y `lineas_max`.
    En modo entero (conteos) el 2.5 de las magnitudes chicas se trunca a 2: no hay media pieza.
    """
    if maximo <= 0:
        return 1, lineas_min - 1
    if entero:
        # El paso más chico del modo entero es 1: con un máximo de centavos ($0.05) no quedaba ningún candidato
        # de 1 o más y la escala se quedaba sin pasos (H169). Se escala como si el máximo fuera 1: $0, $1, $2.
        maximo = max(maximo, 1)
    magnitud = 10 ** math.floor(math.log10(maximo))
    candidatos = sorted({m * magnitud * f for m in (1, 2.5, 5) for f in (0.1, 1, 10)})
    if entero:
        candidatos = sorted({c if float(c).is_integer() else math.floor(c) for c in candidatos if c >= 1})
    opciones = [(paso, math.ceil(maximo / paso)) for paso in candidatos]
    for paso, intervalos in opciones:
        if lineas_min <= intervalos + 1 <= lineas_max:
            return paso, intervalos
    # Solo con máximos diminutos en modo entero (1 o 2 piezas): se completa hasta el mínimo de líneas.
    for paso, intervalos in opciones:
        if intervalos + 1 <= lineas_max:
            return paso, max(intervalos, lineas_min - 1)
    return opciones[-1]
