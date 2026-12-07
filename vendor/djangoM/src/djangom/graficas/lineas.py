"""Gráfica de líneas (serie temporal): una o varias series con leyenda, meta punteada, negativos y huecos.

    from djangom.graficas import LIENZOS_ANCHOS, Serie, adaptable, lineas

    svg = adaptable("anchos", [(a, lineas([Serie("Entradas", e), Serie("Salidas", s)], meses, meta=50_000,
                                          titulo="Flujo", ancho=a)) for a in LIENZOS_ANCHOS])

Mismas reglas que el resto de `djangom.graficas`: eje con `escala_eje` sobre el rango visible (de 3 a 6 líneas
contando la del 0), colores del `Tema`, accesible (aria-label con todos los valores y <title> en cada punto) y el
color nunca solo: cada serie lleva su forma de marcador, también en la leyenda.
"""

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from django.utils.safestring import SafeString, mark_safe

from .escala import escala_eje
from .svg import _abrir, _acomodar, _cerrar, _f, _letra, _num, _texto, _x, ancho_texto, numero
from .tema import Tema, tema_actual

FORMAS = ("circulo", "cuadro", "triangulo", "rombo")


@dataclass(frozen=True)
class Serie:
    """Una línea: `valores` en el orden de las etiquetas; None es un hueco (sin dato), no un cero, y corta la línea.
    Donde se pide una lista de series sirve también una tupla `("Ventas", [3, 5, None, 8])`."""

    nombre: str
    valores: Sequence[float | None]
    color: str = ""  # vacío: el de la serie del tema en su posición


def _marcador(forma: str, x: float, y: float, r: float, color: str, titulo: str) -> str:
    cuerpo = f"<title>{_x(titulo)}</title>" if titulo else ""
    relleno = f'fill="{_x(color)}" stroke="#ffffff" stroke-width="1"'
    if forma == "cuadro":
        return (
            f'<rect x="{_f(x - r)}" y="{_f(y - r)}" width="{_f(2 * r)}" height="{_f(2 * r)}" {relleno}>{cuerpo}</rect>'
        )
    if forma == "triangulo":
        d = f"M{_f(x)} {_f(y - r * 1.2)} L{_f(x + r * 1.1)} {_f(y + r * 0.8)} L{_f(x - r * 1.1)} {_f(y + r * 0.8)} Z"
        return f'<path d="{d}" {relleno}>{cuerpo}</path>'
    if forma == "rombo":
        d = f"M{_f(x)} {_f(y - r * 1.25)} L{_f(x + r * 1.25)} {_f(y)} L{_f(x)} {_f(y + r * 1.25)} L{_f(x - r * 1.25)} {_f(y)} Z"
        return f'<path d="{d}" {relleno}>{cuerpo}</path>'
    return f'<circle cx="{_f(x)}" cy="{_f(y)}" r="{_f(r)}" {relleno}>{cuerpo}</circle>'


def _escala(minimo: float, maximo: float, entero: bool) -> tuple[float, int, int]:
    """(paso, intervalos abajo del 0, intervalos arriba). Con negativos el rango se parte en dos lados y puede
    sumar un intervalo; si pasa de 6 líneas, se pide a `escala_eje` un paso más grande."""
    rango = maximo - minimo
    for lineas_max in (6, 5, 4, 3):
        paso, _ = escala_eje(rango, lineas_max=lineas_max, entero=entero)
        abajo = math.ceil(round(-minimo / paso, 9)) if minimo < 0 else 0
        arriba = math.ceil(round(maximo / paso, 9)) if maximo > 0 else 0
        if abajo + arriba == 0:
            arriba = 2
        if abajo + arriba + 1 <= 6:
            return paso, abajo, max(arriba, 3 - 1 - abajo)
    return paso, abajo, arriba


def lineas(
    series: Sequence[Serie | Sequence],
    etiquetas: Sequence[str],
    meta: float | None = None,
    formato: Callable[[float], str] = numero,
    formato_eje: Callable[[float], str] | None = None,
    *,
    titulo: str,
    ancho: int = 720,
    alto: int = 240,
    tam: float = 12.5,
    texto_meta: str = "Meta",
    texto_hueco: str = "sin dato",
    entero: bool = True,
    tema: Tema | None = None,
) -> SafeString:
    """Líneas sobre un eje modular. `series`: [Serie(nombre, valores)] o tuplas; `etiquetas`: una por posición.

    - Valor None: hueco. La línea se corta ahí; un punto suelto entre dos huecos queda como marcador solo.
    - Negativos: el eje baja del 0 con el mismo paso; la línea del 0 va marcada como base.
    - `meta`: línea horizontal punteada con su rótulo a la derecha; entra a la escala.
    - A la derecha, el último valor de cada serie a la altura donde acaba su línea (sin encimarse con la meta ni
      entre ellos); con más de una serie, leyenda arriba con el marcador y el color de cada una.
    - `entero=False` para series de menos de 1 (tasas, porcentajes en fracción): el paso puede bajar de 1.
    """
    series = [s if isinstance(s, Serie) else Serie(*s) for s in series]
    series = [Serie(s.nombre, [_num(v) for v in s.valores], s.color) for s in series]
    meta = _num(meta)
    n = len(etiquetas)
    visibles = [v for s in series for v in s.valores[:n] if v is not None]
    if not n or not visibles:
        return mark_safe("")
    t = tema_actual(tema)
    formato_eje = formato_eje or formato
    tam = _letra(tam, ancho)
    extremos = visibles + ([meta] if meta is not None else []) + [0]
    paso, abajo, arriba_i = _escala(min(extremos), max(extremos), entero)
    piso, tope = -paso * abajo, paso * arriba_i
    valores_eje = [paso * i for i in range(-abajo, arriba_i + 1)]
    colores = [s.color or t.serie[i % len(t.serie)] for i, s in enumerate(series)]
    ultimos = []  # (índice de serie, último valor no vacío)
    for i, s in enumerate(series):
        presentes = [v for v in s.valores[:n] if v is not None]
        if presentes:
            ultimos.append((i, presentes[-1]))
    rotulo_meta = f"{texto_meta} {formato(meta)}" if meta is not None else ""
    rotulos_der = [formato(v) for _, v in ultimos] + ([rotulo_meta] if meta is not None else [])
    izq = max(ancho_texto(formato_eje(v), tam) for v in valores_eje) + 12
    der = max(ancho_texto(r, tam, negrita=True) for r in rotulos_der) + 14
    # Leyenda: con una sola serie el título ya la nombra. Se parte en renglones si no cabe a lo ancho.
    renglones: list[list[tuple[int, float]]] = []
    if len(series) > 1:
        x, renglon = 0.0, []
        for i, s in enumerate(series):
            largo = 22 + ancho_texto(s.nombre, tam)
            if renglon and x + largo > ancho:
                renglones.append(renglon)
                x, renglon = 0.0, []
            renglon.append((i, x))
            x += largo + 16
        renglones.append(renglon)
    alto_leyenda = len(renglones) * (tam + 8)
    arriba = alto_leyenda + tam / 2 + 6
    abajo_px = tam + 14
    alto_total = alto + alto_leyenda
    alto_util = alto_total - arriba - abajo_px
    ancho_util = ancho - izq - der
    hueco = ancho_util / n
    r = 3.5 if hueco >= 14 else 2.5

    def y_de(valor: float) -> float:
        return arriba + alto_util * (tope - valor) / (tope - piso)

    def x_de(i: int) -> float:
        return izq + hueco * (i + 0.5)

    def lectura(v) -> str:
        return formato(v) if v is not None else texto_hueco

    descripcion = "; ".join(
        f"{s.nombre}: " + ", ".join(f"{e} {lectura(v)}" for e, v in zip(etiquetas, s.valores[:n], strict=False))
        for s in series
    )
    if meta is not None:
        descripcion += f"; {texto_meta.lower()}: {formato(meta)}"
    partes = [_abrir(t, "lineas", ancho, alto_total, titulo, descripcion)]
    for fila, renglon in enumerate(renglones):
        yl = fila * (tam + 8) + tam
        for i, x in renglon:
            partes.append(
                f'<g class="leyenda"><line x1="{_f(x)}" x2="{_f(x + 16)}" y1="{_f(yl - tam * 0.35)}" '
                f'y2="{_f(yl - tam * 0.35)}" stroke="{_x(colores[i])}" stroke-width="2"/>'
                + _marcador(FORMAS[i % len(FORMAS)], x + 8, yl - tam * 0.35, r, colores[i], "")
                + _texto(x + 22, yl, series[i].nombre, tam=tam, color=t.tinta, ancla="start", clase="serie")
                + "</g>"
            )
    for valor in valores_eje:
        y = y_de(valor)
        color = t.base if valor == 0 else t.rejilla
        partes.append(
            f'<line x1="{_f(izq)}" x2="{_f(ancho - der)}" y1="{_f(y)}" y2="{_f(y)}" stroke="{_x(color)}" stroke-width="1"/>'
        )
        partes.append(
            _texto(izq - 8, y + tam * 0.35, formato_eje(valor), tam=tam, color=t.texto, ancla="end", clase="eje")
        )
    etiquetas_cada = max(1, math.ceil((max(ancho_texto(e, tam) for e in etiquetas) + tam) / hueco))
    for i, etiqueta in enumerate(etiquetas):
        if i % etiquetas_cada == 0:
            medio = ancho_texto(etiqueta, tam) / 2
            x = min(max(x_de(i), medio), ancho - medio)
            partes.append(_texto(x, alto_total - 6, etiqueta, tam=tam, color=t.texto, clase="cat"))
    if meta is not None:
        ym = y_de(meta)
        partes.append(
            f'<line class="meta" x1="{_f(izq)}" x2="{_f(ancho - der)}" y1="{_f(ym)}" y2="{_f(ym)}" '
            f'stroke="{_x(t.tinta)}" stroke-width="1.5" stroke-dasharray="4 4"/>'
        )
    for i, s in enumerate(series):
        forma = FORMAS[i % len(FORMAS)]
        tramos, actual = [], []
        for j, v in enumerate(s.valores[:n]):
            if v is None:
                if actual:
                    tramos.append(actual)
                actual = []
            else:
                actual.append((x_de(j), y_de(v)))
        if actual:
            tramos.append(actual)
        partes.append('<g class="serie">')
        for tramo in tramos:
            if len(tramo) > 1:
                puntos = " ".join(f"{_f(x)},{_f(y)}" for x, y in tramo)
                partes.append(
                    f'<polyline points="{puntos}" fill="none" stroke="{_x(colores[i])}" stroke-width="2" '
                    f'stroke-linejoin="round" stroke-linecap="round"/>'
                )
        for j, v in enumerate(s.valores[:n]):
            if v is not None:
                partes.append(
                    _marcador(forma, x_de(j), y_de(v), r, colores[i], f"{s.nombre}, {etiquetas[j]}: {formato(v)}")
                )
        partes.append("</g>")
    # Rótulos de la derecha: centro vertical deseado y alto de cada uno, acomodados para no encimarse.
    deseados = [(y_de(v), formato(v), t.tinta, "ultimo") for _, v in ultimos]
    if meta is not None:
        deseados.append((y_de(meta), rotulo_meta, t.tinta, "meta"))
    orden = sorted(range(len(deseados)), key=lambda k: deseados[k][0])
    centros = _acomodar([(deseados[k][0], tam + 2) for k in orden], arriba - tam / 2, alto_total - abajo_px, hueco=0)
    for k, cy in zip(orden, centros, strict=True):
        _, texto, color, clase = deseados[k]
        partes.append(
            _texto(ancho - der + 8, cy + tam * 0.35, texto, tam=tam, color=color, peso=600, ancla="start", clase=clase)
        )
    return _cerrar(partes)
