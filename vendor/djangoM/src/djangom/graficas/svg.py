"""Gráficas en SVG generadas en el servidor: sin JS, iguales en pantalla, impresión y PDF.

- Escala modular del eje (regla de Chamba, `escala_eje`): el paso sale del máximo visible, escalera
  1-2.5-5 × 10^n, para dibujar de 3 a 6 líneas contando la del 0. Nunca un paso fijo.
- Accesibles: role="img" con aria-label que trae todos los valores; cada barra con su <title>; el valor siempre
  impreso y el color nunca solo (glifo en el semáforo, etiqueta en rieles). Unas barras con enlaces usan
  role="group": dentro de un role="img" los enlaces no llegarían al lector de pantalla.
- Todo el estilo va en atributos de presentación, con los colores del `Tema`: no dependen de una hoja de estilos.
  Las clases (`eje`, `valor`, `cat`…) solo sirven de gancho para pruebas y CSS.
- Sin recursos externos: la fuente es la del tema y la pone la página (o el PDF) con su @font-face.
- Legibles en cualquier pantalla: un SVG encoge su texto junto con el dibujo, así que columnas, embudo y barras se
  dibujan en varios lienzos (`adaptable`) con el texto a su tamaño real, y la página muestra el que cabe en su
  panel. El layout de cada lienzo se calcula de su ancho: cuántas etiquetas caben, si caben las cifras.

Tipos: `columnas` (eje modular, meta opcional), `barras` (riel horizontal), `embudo`, `divergente` (arriba y abajo
con eje simétrico), `apilada` (100 %) y `semaforo` (celdas con glifo por estado), más `glifo` suelto para leyendas.
"""

import math
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal
from html import escape

from django.utils.safestring import SafeString, mark_safe

from .escala import escala_eje
from .tema import Tema, tema_actual

# Lienzos de cada familia, de mayor a menor. graficas.css muestra cada uno desde el ancho de panel en que su texto
# sigue en LETRA_MINIMA o más (≈0.88 × lienzo); si cambian aquí, cambian allá (la suite lo comprueba). Están
# elegidos para paneles reales: 926 px a 1280 de pantalla (antes caía al lienzo de 600 y perdía las cifras),
# 826 a 1180, 670-702 en tableta y 1024, 432-512 los paneles a dos columnas, 262-372 en el teléfono.
LIENZOS_ANCHOS = (1040, 820, 680, 320)  # columnas y embudo, a todo el ancho
# Barras: a dos columnas en escritorio, a una en tableta y teléfono. Los de 1040 y 820 son para el panel de barras
# que va a todo el ancho (el último en lugar impar): con el de 720 como mayor quedaba un dibujo chico centrado,
# con 100-180 px de hueco a cada lado y sin alinear con su título (F50).
LIENZOS_MEDIOS = (1040, 820, 720, 520, 420, 320)
LIENZO_ANGOSTO = 320  # el de teléfono: su letra va 1 px más grande porque en uno de 320 se encoge a PANEL_MINIMO
PANEL_MINIMO = 262  # el panel más angosto: teléfono de 320 px menos márgenes y relleno
LETRA_MINIMA = 11

TAM_EJE = 10.5  # divergente: números del eje y etiquetas de categoría
TAM_VALOR = 11  # divergente: valor sobre cada barra


@dataclass(frozen=True)
class Fila:
    """Una fila de `barras` o un segmento de `apilada`. Donde se pide una lista de filas sirve también una tupla
    con los campos en este orden: `("Norte", 12, "12 · 40%")`."""

    etiqueta: str
    valor: float
    texto: str = ""  # lo que se lee a la derecha del riel; vacío: el valor con `numero`
    color: str = ""  # vacío: el del tema (o el de `colores=`)
    url: str = ""  # la fila enlaza aquí (las barras pasan a role="group")


@dataclass(frozen=True)
class Celda:
    """Una celda del semáforo. `estado` es una llave de `Tema.semaforo`; `del_periodo` la enmarca (si no lo son
    todas) y `actual` le pone el borde aunque su estado no lo traiga."""

    etiqueta: str
    valor: float | None
    estado: str = "futuro"
    del_periodo: bool = False
    actual: bool = False
    nota: str = ""  # sustituye al <title> de la celda


@dataclass(frozen=True)
class Tramo:
    """Un tramo de la franja bajo el semáforo: qué rige de la celda `inicio` a la `inicio + cuantos - 1`.
    `tono`: «» (el primero), «nueva» (otro valor) o «sin» (celdas sin él, en línea punteada)."""

    etiqueta: str
    inicio: int
    cuantos: int
    tono: str = ""


# --- Utilidades ---------------------------------------------------------------------------------------------


def _x(texto) -> str:
    """Texto o atributo XML escapado."""
    return escape(str(texto), quote=True)


def _f(n: float) -> str:
    """Coordenada con un decimal, sin «.0» ni «-0»."""
    texto = f"{n:.1f}"
    if texto.endswith(".0"):
        texto = texto[:-2]
    return "0" if texto == "-0" else texto


def numero(valor) -> str:
    """Formato por defecto de las cifras: «1,234»; con un decimal si el valor no es entero («12.5»)."""
    if valor is None:
        return ""
    if isinstance(valor, Decimal):
        valor = float(valor)  # un Decimal de 12.5 caía en round() y se leía «12»
    if isinstance(valor, float) and not valor.is_integer():
        return f"{valor:,.1f}"
    return f"{round(valor):,}"


def _porcentaje(valor, total) -> str:
    """Parte de un total para leer: «84 %», como djangom.formato en las tablas (vacío sin total)."""
    if not total or valor is None:
        return ""
    return f"{100 * float(valor) / float(total):.0f} %"


def ancho_texto(texto, tam: float, negrita: bool = False) -> float:
    """Ancho aproximado de un texto en una sans-serif de sistema, sin medir: el mismo resultado en pantalla y PDF.
    Por clase de carácter, para no reservar lo mismo a «iii» que a «MMM»; peca de ancho, nunca de angosto."""
    total = 0.0
    for c in str(texto):
        if c in " .,:;'|!ilj·":
            total += 0.29
        elif c in "frt()-−/":
            total += 0.38
        elif c.isdigit():
            total += 0.6
        elif c in "mwMW%":
            total += 0.86
        elif c.isupper():
            total += 0.68
        else:
            total += 0.55
    return total * tam * (1.06 if negrita else 1.0)


# Verdana y DejaVu Sans (lo que cae en Windows, Android y Linux sin Inter) miden hasta 1.2 veces lo que estima
# `ancho_texto` (medido en Chromium; Inter y SF, ≈ 1.0). Un rótulo recortado reserva ese margen; el resto del
# layout no, porque se quedaría sin cifras de eje.
MARGEN_FUENTE_ROTULO = 1.2


def recortar(texto, ancho: float, tam: float, negrita: bool = False) -> str:
    """El texto, o su principio con «…» si no cabe en `ancho` (el completo va en el <title>).
    Cabe también con una fuente de reemplazo más ancha que Inter (`MARGEN_FUENTE_ROTULO`)."""
    texto = str(texto)
    ancho = ancho / MARGEN_FUENTE_ROTULO
    if ancho_texto(texto, tam, negrita) <= ancho:
        return texto
    while texto and ancho_texto(texto + "…", tam, negrita) > ancho:
        texto = texto[:-1]
    return texto.rstrip() + "…"


def _letra(tam: float, ancho: float) -> float:
    """En el lienzo de teléfono la letra va 1 px más grande: en una pantalla de 320 px se encoge a PANEL_MINIMO
    y así no baja de LETRA_MINIMA (12.5 × 262/320 daba 10.2 px)."""
    return tam + 1 if ancho <= LIENZO_ANGOSTO else tam


def _texto(
    x: float, y: float, contenido, *, tam: float, color: str, peso: int = 400, ancla: str = "middle", clase: str = ""
) -> str:
    clase_attr = f' class="{clase}"' if clase else ""
    return (
        f'<text x="{_f(x)}" y="{_f(y)}" font-size="{_f(tam)}" fill="{_x(color)}" font-weight="{peso}" '
        f'text-anchor="{ancla}"{clase_attr}>{_x(contenido)}</text>'
    )


def _abrir(t: Tema, tipo: str, ancho: float, alto: float, titulo: str, valores: str, rol: str = "img") -> str:
    return (
        f'<svg xmlns="http://www.w3.org/2000/svg" class="grafica-svg grafica-{tipo}" '
        f'viewBox="0 0 {_f(ancho)} {_f(alto)}" width="{_f(ancho)}" height="{_f(alto)}" role="{rol}" '
        f'aria-label="{_x(titulo)}: {_x(valores)}" font-family="{_x(t.fuente)}">'
    )


def _cerrar(partes: list[str]) -> SafeString:
    partes.append("</svg>")
    return mark_safe("".join(partes))


def _num(valor):
    """Un valor de los datos como número de Python. Sum y Avg sobre un DecimalField dan Decimal, que no se mezcla con
    los float de la escala y los anchos (TypeError); los enteros quedan enteros para que un conteo se lea «200»."""
    if valor is None:
        return None
    valor = float(valor)
    return int(valor) if valor.is_integer() else valor


def _filas(datos: Iterable[Fila | Sequence]) -> list[Fila]:
    filas = [d if isinstance(d, Fila) else Fila(*d) for d in datos]
    return [replace(f, valor=_num(f.valor)) for f in filas]


def adaptable(familia: str, variantes: list[tuple[int, SafeString]]) -> SafeString:
    """La misma gráfica en cada lienzo de su familia («anchos» o «medios»), [(ancho, svg)] de mayor a menor.

    La página muestra solo el que cabe (container queries en graficas.css); sin ellas, el mayor.
    Los ocultos van con display:none, así que el lector de pantalla tampoco los lee dos veces.
    """
    if not variantes or not variantes[0][1]:
        return mark_safe("")
    cuerpo = "".join(f'<div class="l{ancho}">{svg}</div>' for ancho, svg in variantes)
    return mark_safe(f'<div class="adaptable {_x(familia)}">{cuerpo}</div>')


# --- Columnas -----------------------------------------------------------------------------------------------


def _columnas_por_venir(
    datos, titulo: str, ancho: int, alto: int, tam: float, texto_futuro: str, t: Tema
) -> SafeString:
    """Periodo sin un solo dato: una franja con su rótulo y los meses, sin eje (de un máximo de 0 saldría «$0, $1, $2»)."""
    descripcion = "; ".join(f"{e}: {texto_futuro.lower()}" for e, _ in datos)
    arriba, abajo, lado = tam + 10, tam + 14, 6
    alto_util = alto - arriba - abajo
    hueco = (ancho - 2 * lado) / len(datos)
    cada = max(1, math.ceil((max(ancho_texto(str(e), tam) for e, _ in datos) + tam) / hueco))
    partes = [
        _abrir(t, "columnas", ancho, alto, titulo, descripcion),
        f'<rect class="por-venir" x="{_f(lado)}" y="{_f(arriba)}" width="{_f(ancho - 2 * lado)}" '
        f'height="{_f(alto_util)}" fill="{_x(t.fondo)}"/>',
        _texto(ancho / 2, arriba + alto_util / 2 + tam * 0.35, texto_futuro, tam=tam, color=t.texto),
        f'<line x1="{_f(lado)}" x2="{_f(ancho - lado)}" y1="{_f(arriba + alto_util)}" y2="{_f(arriba + alto_util)}" '
        f'stroke="{_x(t.base)}" stroke-width="1"/>',
    ]
    for i, (etiqueta, _) in enumerate(datos):
        if i % cada == 0:
            x = lado + hueco * (i + 0.5)
            partes.append(_texto(x, arriba + alto_util + tam + 6, etiqueta, tam=tam, color=t.texto, clase="cat"))
    return _cerrar(partes)


def columnas(
    datos: Sequence[tuple[str, float | None]],
    formato: Callable[[float], str] = numero,
    formato_eje: Callable[[float], str] | None = None,
    *,
    titulo: str,
    ancho: int = 720,
    alto: int = 240,
    tam: float = 12.5,
    parciales: dict[int, str] | None = None,
    meta: float | None = None,
    texto_meta: str = "Meta",
    texto_futuro: str = "Por venir",
    tema: Tema | None = None,
) -> SafeString:
    """Columnas verticales con eje modular. `datos`: [(etiqueta, valor)].

    - Valor None: todavía no ocurre. No es un cero: va sin barra, sobre una franja `texto_futuro`.
    - `parciales`: {índice: qué abarca} de las columnas que no son un periodo completo (el mes de hoy, los
      meses que un rango corta). Van en el segundo color de la serie para que no se lean como una caída frente a
      los completos, y lo que abarcan se dice en el <title> y en la descripción para el lector de pantalla.
    - `meta`: una línea horizontal con su rótulo a la derecha; entra al máximo de la escala.
    """
    datos = [(e, _num(v)) for e, v in datos]
    meta = _num(meta)
    if not datos:
        return mark_safe("")
    t = tema_actual(tema)
    formato_eje = formato_eje or formato
    parciales = parciales or {}
    tam = _letra(tam, ancho)
    if all(v is None for _, v in datos) and meta is None:
        return _columnas_por_venir(datos, titulo, ancho, alto, tam, texto_futuro, t)
    maximo = max([v for _, v in datos if v is not None] + [meta or 0, 0])
    paso, intervalos = escala_eje(maximo, entero=True)
    tope = paso * intervalos
    rotulo_meta = f"{texto_meta} {formato(meta)}" if meta is not None else ""
    izq = max(ancho_texto(formato_eje(paso * i), tam) for i in range(intervalos + 1)) + 12
    der = 6 + (ancho_texto(rotulo_meta, tam, negrita=True) + 8 if meta is not None else 0)
    arriba, abajo = tam + 10, tam + 14
    alto_util = alto - arriba - abajo
    ancho_util = ancho - izq - der
    hueco = ancho_util / len(datos)
    barra = min(46.0, hueco * 0.62)
    # Etiquetas del eje x: tantas como quepan sin encimarse. Cifras sobre las barras: solo si caben todas.
    etiquetas_cada = max(1, math.ceil((max(ancho_texto(e, tam) for e, _ in datos) + tam) / hueco))
    con_cifras = all(ancho_texto(formato(v), tam, negrita=True) + 4 <= hueco for _, v in datos if v)
    nombres = [f"{e} ({parciales[i]})" if i in parciales else str(e) for i, (e, _) in enumerate(datos)]
    descripcion = "; ".join(
        f"{n}: {formato(v) if v is not None else texto_futuro.lower()}"
        for n, (_, v) in zip(nombres, datos, strict=True)
    )
    if meta is not None:
        descripcion += f"; {texto_meta.lower()}: {formato(meta)}"
    partes = [_abrir(t, "columnas", ancho, alto, titulo, descripcion)]
    futuros = [i for i, (_, v) in enumerate(datos) if v is None]
    if futuros:
        x0 = izq + hueco * futuros[0]
        partes.append(
            f'<rect class="por-venir" x="{_f(x0)}" y="{_f(arriba)}" width="{_f(ancho - der - x0)}" '
            f'height="{_f(alto_util)}" fill="{_x(t.fondo)}"/>'
        )
        if ancho - der - x0 >= ancho_texto(texto_futuro, tam) + 12:
            partes.append(_texto((x0 + ancho - der) / 2, arriba + tam + 6, texto_futuro, tam=tam, color=t.texto))
    for i in range(intervalos + 1):
        valor = paso * i
        y = arriba + alto_util - alto_util * valor / tope
        # La del 0 más marcada: es la base de las barras, no una línea más de la rejilla.
        color = t.base if i == 0 else t.rejilla
        partes.append(
            f'<line x1="{_f(izq)}" x2="{_f(ancho - der)}" y1="{_f(y)}" y2="{_f(y)}" stroke="{_x(color)}" stroke-width="1"/>'
        )
        partes.append(
            _texto(izq - 8, y + tam * 0.35, formato_eje(valor), tam=tam, color=t.texto, ancla="end", clase="eje")
        )
    for i, (etiqueta, valor) in enumerate(datos):
        x = izq + hueco * i + (hueco - barra) / 2
        if valor is not None:
            h = alto_util * valor / tope if tope else 0
            y = arriba + alto_util - h
            color = t.serie[1 % len(t.serie)] if i in parciales else t.serie[0]
            partes.append(
                f'<rect x="{_f(x)}" y="{_f(y)}" width="{_f(barra)}" height="{_f(max(h, 0))}" rx="3" '
                f'fill="{_x(color)}"><title>{_x(nombres[i])}: {_x(formato(valor))}</title></rect>'
            )
            if con_cifras and valor:
                partes.append(
                    _texto(x + barra / 2, y - 6, formato(valor), tam=tam, color=t.tinta, peso=600, clase="valor")
                )
        if i % etiquetas_cada == 0:
            partes.append(
                _texto(x + barra / 2, arriba + alto_util + tam + 6, etiqueta, tam=tam, color=t.texto, clase="cat")
            )
    if meta is not None:
        ym = arriba + alto_util - alto_util * meta / tope
        partes.append(
            f'<line x1="{_f(izq)}" x2="{_f(ancho - der)}" y1="{_f(ym)}" y2="{_f(ym)}" stroke="{_x(t.tinta)}" stroke-width="1.5"/>'
        )
        partes.append(
            _texto(
                ancho - der + 8,
                ym + tam * 0.35,
                rotulo_meta,
                tam=tam,
                color=t.tinta,
                peso=600,
                ancla="start",
                clase="meta",
            )
        )
    return _cerrar(partes)


# --- Barras horizontales (riel) -----------------------------------------------------------------------------


def barras(
    datos: Sequence[Fila | Sequence],
    *,
    titulo: str,
    ancho: int = 520,
    colores: Sequence[str] | None = None,
    tam: float = 13,
    columna: str = "",
    texto_enlace: str = "Ver el detalle",
    tema: Tema | None = None,
    maximo: float | None = None,
) -> SafeString:
    """Barras horizontales (riel): [Fila(etiqueta, valor, texto a la derecha)] o tuplas. Ordenar antes de llamar.

    La etiqueta va arriba de su riel (recortada con «…» si no cabe; completa en el <title>) y el texto a la derecha.
    `colores`: uno por fila, en el orden de `datos` (o una paleta corta que se repite); el `color` de una fila
    gana sobre los dos. Sin ninguno, el primero de la serie del tema.
    `columna`: el texto a la derecha más largo de todas las barras de la página. Cada una reserva su ancho, así que
    en paneles del mismo lienzo las pistas acaban en el mismo x; si no, acababan donde dejara la cifra de cada panel
    y, uno bajo otro, se veían escalonadas (F37). Si esa columna dejara la pista en menos de la mitad del lienzo
    (el de teléfono), el panel usa la suya: barras cortas no valen la alineación.
    Una fila con `url` envuelve su dibujo en un enlace con `texto_enlace` en su aria-label, y el SVG pasa a
    role="group": dentro de un role="img" el lector de pantalla no llega a los enlaces.
    `maximo`: el valor que llena el riel (100 para porcentajes). Sin él, la barra más alta llena el riel y un 33 %
    solo se veía lleno (comedores, cumplimiento de bandejas).
    """
    filas = _filas(datos)
    if not filas:
        return mark_safe("")
    t = tema_actual(tema)
    tam = _letra(tam, ancho)
    fila_alto = 16
    paso_fila = tam + 6 + fila_alto + 14
    alto = len(filas) * paso_fila
    maximo = _num(maximo) if maximo and maximo > 0 else max(f.valor for f in filas) or 1
    textos = [f.texto or numero(f.valor) for f in filas]
    zona_texto = max(ancho_texto(x, tam, negrita=True) for x in textos) + 12
    comun = ancho_texto(columna, tam, negrita=True) + 12
    if zona_texto < comun <= ancho / 2:
        zona_texto = comun
    ancho_util = ancho - zona_texto
    con_enlaces = any(f.url for f in filas)
    descripcion = "; ".join(f"{f.etiqueta}: {x}" for f, x in zip(filas, textos, strict=True))
    partes = [_abrir(t, "barras", ancho, alto, titulo, descripcion, rol="group" if con_enlaces else "img")]
    y = 2
    for i, (f, texto) in enumerate(zip(filas, textos, strict=True)):
        color = f.color or (colores[i % len(colores)] if colores else t.serie[0])
        rotulo = f"{f.etiqueta}: {texto}"
        yb = y + tam + 6
        w = max(min(ancho_util * f.valor / maximo, ancho_util), 3 if f.valor else 0)
        cuerpo = (
            _texto(
                0,
                y + tam,
                recortar(f.etiqueta, ancho, tam, negrita=True),
                tam=tam,
                color=t.tinta,
                peso=600,
                ancla="start",
                clase="cat",
            )
            + f'<rect x="0" y="{_f(yb)}" width="{_f(ancho_util)}" height="{fila_alto}" rx="8" fill="{_x(t.riel)}"/>'
            + f'<rect x="0" y="{_f(yb)}" width="{_f(w)}" height="{fila_alto}" rx="8" fill="{_x(color)}"><title>{_x(rotulo)}</title></rect>'
            + _texto(
                ancho,
                yb + fila_alto / 2 + tam * 0.35,
                texto,
                tam=tam,
                color=t.tinta,
                peso=600,
                ancla="end",
                clase="valor",
            )
        )
        if f.url:
            cuerpo = f'<a href="{_x(f.url)}" aria-label="{_x(f"{rotulo}. {texto_enlace}")}">{cuerpo}</a>'
        partes.append(f'<g class="fila">{cuerpo}</g>')
        y += paso_fila
    return _cerrar(partes)


# --- Embudo -------------------------------------------------------------------------------------------------


def embudo(
    pasos: Sequence[tuple[str, int]], *, titulo: str, ancho: int = 720, tam: float = 13, tema: Tema | None = None
) -> SafeString:
    """Embudo: cada paso es una barra centrada proporcional al primero, con su conteo y el % del paso anterior.

    En lienzos anchos la etiqueta va a la izquierda y la cifra a la derecha; en los angostos (menos de 480)
    las dos van en una línea arriba de su barra, para que la barra use todo el ancho.
    """
    pasos = [(e, _num(v) or 0) for e, v in pasos]
    if not pasos or not pasos[0][1]:
        return mark_safe("")
    t = tema_actual(tema)
    tam = _letra(tam, ancho)
    base = pasos[0][1]
    cifras, notas, anterior = [], [], None
    for _, valor in pasos:
        # Después de un paso en 0 no hay porcentaje: 0 de 0 no está definido (no es «0 %»).
        cifras.append(f"{valor:,}" + (f"  ·  {_porcentaje(valor, anterior)}" if anterior else ""))
        notas.append(f" ({_porcentaje(valor, anterior)} del paso anterior)" if anterior else "")
        anterior = valor or None
    descripcion = "; ".join(f"{e}: {v:,}{n}" for (e, v), n in zip(pasos, notas, strict=True))
    apilado = ancho < 480
    if apilado:
        alto_barra, separacion = 22, 12
        alto_paso = tam + 6 + alto_barra + separacion
        izq, ancho_util = 0, ancho
    else:
        alto_barra, separacion = 40, 10
        alto_paso = alto_barra + separacion
        izq = max(ancho_texto(e, tam, negrita=True) for e, _ in pasos) + 16
        ancho_util = ancho - izq - (max(ancho_texto(c, tam) for c in cifras) + 16)
    partes = [_abrir(t, "embudo", ancho, len(pasos) * alto_paso, titulo, descripcion)]
    for i, ((etiqueta, valor), cifra, nota) in enumerate(zip(pasos, cifras, notas, strict=True)):
        y = i * alto_paso
        if apilado:
            partes.append(_texto(0, y + tam, etiqueta, tam=tam, color=t.tinta, peso=600, ancla="start", clase="cat"))
            partes.append(_texto(ancho, y + tam, cifra, tam=tam, color=t.texto, ancla="end", clase="valor"))
            yb = y + tam + 6
        else:
            yb = y
            medio = yb + alto_barra / 2 + tam * 0.35
            partes.append(_texto(izq - 14, medio, etiqueta, tam=tam, color=t.tinta, peso=600, ancla="end", clase="cat"))
            partes.append(
                _texto(izq + ancho_util + 14, medio, cifra, tam=tam, color=t.texto, ancla="start", clase="valor")
            )
        w = max(ancho_util * valor / base, 4 if valor else 0)
        partes.append(
            f'<rect x="{_f(izq + (ancho_util - w) / 2)}" y="{_f(yb)}" width="{_f(w)}" height="{alto_barra}" '
            f'rx="{8 if apilado else 10}" fill="{_x(t.embudo[i % len(t.embudo)])}">'
            f"<title>{_x(etiqueta)}: {valor:,}{_x(nota)}</title></rect>"
        )
    return _cerrar(partes)


# --- Divergente: arriba y abajo con eje simétrico -----------------------------------------------------------


def divergente(
    datos: Sequence[tuple[str, float, float]],
    *,
    titulo: str,
    series: tuple[str, str] = ("arriba", "abajo"),
    ancho: int = 520,
    alto: int = 160,
    colores: tuple[str, str] | None = None,
    formato: Callable[[float], str] = numero,
    tema: Tema | None = None,
) -> SafeString:
    """Dos series que se restan, [(etiqueta, arriba, abajo)]: altas hacia arriba y bajas hacia abajo del 0.

    `series` nombra las dos en el aria-label y en cada <title> («12 altas»). El eje es el mismo arriba y abajo,
    con la escala modular sobre el mayor de los dos lados: de 2 a 4 líneas por lado contando la del 0.
    """
    datos = [(e, _num(a), _num(z)) for e, a, z in datos]
    if not datos:
        return mark_safe("")
    t = tema_actual(tema)
    color_arriba, color_abajo = colores or (t.serie[0], t.serie[1 % len(t.serie)])
    serie_arriba, serie_abajo = series
    descripcion = "; ".join(
        f"{e}: {formato(a or 0)} {serie_arriba}, {formato(z or 0)} {serie_abajo}" for e, a, z in datos
    )
    izq, der, arriba, abajo = 34, 8, 16, 22 + 14
    paso, intervalos = escala_eje(
        max([a or 0 for _, a, _ in datos] + [z or 0 for _, _, z in datos]), lineas_min=2, lineas_max=4
    )
    tope = paso * intervalos
    izq = max(izq, max(ancho_texto(formato(paso * i), TAM_EJE) for i in range(intervalos + 1)) + 10)
    mitad = (alto - arriba - abajo) / 2
    centro = arriba + mitad
    partes = [_abrir(t, "divergente", ancho, alto, titulo, descripcion)]
    for i in range(-intervalos, intervalos + 1):
        yy = centro - mitad * i / intervalos
        color = t.base if i == 0 else t.rejilla
        partes.append(
            f'<line x1="{_f(izq)}" x2="{_f(ancho - der)}" y1="{_f(yy)}" y2="{_f(yy)}" stroke="{_x(color)}" stroke-width="1"/>'
        )
        partes.append(
            _texto(izq - 6, yy + 3.5, formato(abs(paso * i)), tam=TAM_EJE, color=t.texto, ancla="end", clase="eje")
        )
    banda = (ancho - izq - der) / len(datos)
    ancho_barra = min(24, banda * 0.45)
    for i, (etiqueta, a, z) in enumerate(datos):
        cx = izq + banda * i + banda / 2
        x0 = cx - ancho_barra / 2
        a, z = a or 0, z or 0
        if a:
            h = mitad * a / tope
            partes.append(
                f'<rect x="{_f(x0)}" y="{_f(centro - h)}" width="{_f(ancho_barra)}" height="{_f(h)}" rx="3" fill="{_x(color_arriba)}">'
                f"<title>{_x(f'{etiqueta}: {formato(a)} {serie_arriba}')}</title></rect>"
            )
            partes.append(
                _texto(cx, centro - h - 5, f"+{formato(a)}", tam=TAM_VALOR, color=t.tinta, peso=600, clase="valor")
            )
        if z:
            h = mitad * z / tope
            partes.append(
                f'<rect x="{_f(x0)}" y="{_f(centro + 1)}" width="{_f(ancho_barra)}" height="{_f(h)}" rx="3" fill="{_x(color_abajo)}">'
                f"<title>{_x(f'{etiqueta}: {formato(z)} {serie_abajo}')}</title></rect>"
            )
            partes.append(
                _texto(cx, centro + h + 14, f"−{formato(z)}", tam=TAM_VALOR, color=t.tinta, peso=600, clase="valor")
            )
        partes.append(
            _texto(cx, alto - 6, recortar(etiqueta, banda - 4, TAM_EJE), tam=TAM_EJE, color=t.texto, clase="cat")
        )
    return _cerrar(partes)


# --- Apilada 100 % ------------------------------------------------------------------------------------------


def apilada(
    datos: Sequence[Fila | Sequence], *, titulo: str, ancho: int = 520, alto: int = 18, tema: Tema | None = None
) -> SafeString:
    """Una barra al 100 % partida en segmentos, [Fila(etiqueta, valor)] o tuplas, con 2 px entre segmentos.

    Los colores recorren la serie del tema salvo que la fila traiga el suyo. El aria-label y cada <title> dicen
    la cifra y su parte del total, así que el color nunca va solo. Sin nada que sumar no se dibuja.
    """
    filas = _filas(datos)
    total = sum(f.valor for f in filas)
    if not filas or total <= 0:
        return mark_safe("")
    t = tema_actual(tema)
    descripcion = "; ".join(f"{f.etiqueta} {numero(f.valor)} ({_porcentaje(f.valor, total)})" for f in filas)
    partes = [_abrir(t, "apilada", ancho, alto, titulo, descripcion)]
    segmentos = [(i, f) for i, f in enumerate(filas) if f.valor > 0]
    hueco = 2
    disponible = ancho - hueco * (len(segmentos) - 1)
    x = 0.0
    for i, f in segmentos:
        largo = disponible * float(f.valor) / total
        color = f.color or t.serie[i % len(t.serie)]
        partes.append(
            f'<rect x="{_f(x)}" y="0" width="{_f(max(largo, 2))}" height="{_f(alto)}" rx="3" fill="{_x(color)}">'
            f"<title>{_x(f'{f.etiqueta}: {numero(f.valor)} ({_porcentaje(f.valor, total)})')}</title></rect>"
        )
        x += largo + hueco
    return _cerrar(partes)


# --- Semáforo (glifo por estado además del color) -----------------------------------------------------------

_GLIFOS = {
    "check": '<path d="M1.6 5.3 L4.1 7.8 L8.6 2.6" fill="none" stroke="{c}" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/>',
    "x": '<path d="M2.3 2.3 L7.7 7.7 M7.7 2.3 L2.3 7.7" fill="none" stroke="{c}" stroke-width="1.7" stroke-linecap="round"/>',
    "reloj": '<circle cx="5" cy="5" r="4" fill="none" stroke="{c}" stroke-width="1.4"/><path d="M5 2.9 V5.2 L6.6 6.2" fill="none" stroke="{c}" stroke-width="1.4" stroke-linecap="round"/>',
    "guion": '<path d="M2.2 5 H7.8" fill="none" stroke="{c}" stroke-width="1.7" stroke-linecap="round"/>',
}


def glifo(estado: str, tam: float = 10, *, tema: Tema | None = None) -> SafeString:
    """Glifo de un estado del semáforo como SVG suelto (leyendas), decorativo (aria-hidden)."""
    datos = tema_actual(tema).semaforo.get(estado)
    if not datos or not datos.glifo:
        return mark_safe("")
    cuerpo = _GLIFOS[datos.glifo].format(c=_x(datos.tinta))
    return mark_safe(
        f'<svg xmlns="http://www.w3.org/2000/svg" class="grafica-glifo" viewBox="0 0 10 10" width="{_f(tam)}" '
        f'height="{_f(tam)}" aria-hidden="true">{cuerpo}</svg>'
    )


def semaforo(
    celdas: Sequence[Celda | Sequence],
    *,
    titulo: str,
    ancho: int = 500,
    alto: int = 58,
    tramos: Sequence[Tramo | Sequence] = (),
    formato: Callable[[float], str] = numero,
    texto_periodo: str = "del periodo",
    tema: Tema | None = None,
) -> SafeString:
    """Una fila de celdas (los meses del año contra su meta, p. ej.), cada una con glifo, cifra y etiqueta.

    - El estado de cada celda sale de `Tema.semaforo`: fondo, tinta, glifo y borde. Uno que no esté truena.
    - Las celdas `del_periodo` van enmarcadas en tinta; si lo son todas (el año completo), el marco no se dibuja.
    - `tramos`: con más de un valor de referencia en la fila, una franja de 22 px bajo las celdas dice cuál rige
      cada tramo, con un corchete y su etiqueta.
    """
    celdas = [c if isinstance(c, Celda) else Celda(*c) for c in celdas]
    if not celdas:
        return mark_safe("")
    t = tema_actual(tema)
    tramos = [x if isinstance(x, Tramo) else Tramo(*x) for x in tramos]
    for c in celdas:
        if c.estado not in t.semaforo:
            raise ValueError(f"Estado de semáforo desconocido: {c.estado} (el tema trae {', '.join(t.semaforo)})")
    n = len(celdas)
    hueco, margen = 6, 1.5
    celda = (ancho - 2 * margen - hueco * (n - 1)) / n
    alto_celda = alto - 2 * margen
    marcar = not all(c.del_periodo for c in celdas)

    def cifra(c: Celda, vacio: str) -> str:
        return vacio if c.estado == "futuro" or c.valor is None else formato(c.valor)

    textos = [
        f"{c.etiqueta} {cifra(c, 'sin dato')}, {t.semaforo[c.estado].etiqueta.lower()}"
        + (f", {texto_periodo}" if marcar and c.del_periodo else "")
        for c in celdas
    ]
    franja = 22 if tramos else 0
    descripcion = "; ".join(textos)
    if tramos:
        nombres = [c.etiqueta for c in celdas]
        descripcion += ". " + ", ".join(
            f"{x.etiqueta} en {nombres[x.inicio]}"
            if x.cuantos == 1
            else f"{x.etiqueta} de {nombres[x.inicio]} a {nombres[x.inicio + x.cuantos - 1]}"
            for x in tramos
        )
    partes = [_abrir(t, "semaforo", ancho, alto + franja, titulo, descripcion)]
    for i, c in enumerate(celdas):
        estado = t.semaforo[c.estado]
        x = margen + i * (celda + hueco)
        cx = x + celda / 2
        valor = cifra(c, "–")
        partes.append(
            f'<g class="celda {_x(c.estado)}"><title>{_x(c.nota or f"{c.etiqueta}: {valor}, {estado.etiqueta.lower()}")}</title>'
        )
        partes.append(
            f'<rect x="{_f(x)}" y="{_f(margen)}" width="{_f(celda)}" height="{_f(alto_celda)}" rx="7" fill="{_x(estado.fondo)}"/>'
        )
        if marcar and c.del_periodo:
            partes.append(
                f'<rect x="{_f(x + 1)}" y="{_f(margen + 1)}" width="{_f(celda - 2)}" height="{_f(alto_celda - 2)}" rx="6" '
                f'fill="none" stroke="{_x(t.tinta)}" stroke-width="2"/>'
            )
        elif estado.borde or c.actual:
            partes.append(
                f'<rect x="{_f(x + 0.75)}" y="{_f(margen + 0.75)}" width="{_f(celda - 1.5)}" height="{_f(alto_celda - 1.5)}" '
                f'rx="6.5" fill="none" stroke="{_x(estado.borde or estado.tinta)}" stroke-width="1.5"/>'
            )
        # De arriba abajo: glifo (6 a 16), cifra centrada en lo que queda y etiqueta al pie de la celda.
        pie = margen + alto_celda - 6
        valor_y = (16 + pie - 8) / 2 + margen + 5.5
        if estado.glifo:
            partes.append(
                f'<g transform="translate({_f(cx - 5)} {_f(margen + 6)})">{_GLIFOS[estado.glifo].format(c=_x(estado.tinta))}</g>'
            )
        partes.append(_texto(cx, valor_y, valor, tam=15, color=estado.tinta, peso=700, clase="valor"))
        partes.append(_texto(cx, pie, c.etiqueta, tam=10, color=estado.tinta, peso=600, clase="cat"))
        partes.append("</g>")
    corchetes = [
        (margen + x.inicio * (celda + hueco) + 1, margen + (x.inicio + x.cuantos - 1) * (celda + hueco) + celda - 1)
        for x in tramos
    ]
    # Cada etiqueta al centro de su corchete, salvo que se salga del lienzo o se encime con la vecina: un tramo de
    # una celda en la orilla es más angosto que su etiqueta, y WeasyPrint recorta lo que pasa del borde del SVG.
    centros = _acomodar(
        [
            ((x1 + x2) / 2, ancho_texto(x.etiqueta, 10, negrita=True))
            for x, (x1, x2) in zip(tramos, corchetes, strict=True)
        ],
        margen,
        ancho - margen,
    )
    for x, (x1, x2), cx in zip(tramos, corchetes, centros, strict=True):
        y = alto + 3
        color = t.serie[0] if x.tono == "nueva" else t.texto
        guiones = ' stroke-dasharray="3 3"' if x.tono == "sin" else ""
        partes.append(f'<g class="franja {_x(x.tono or "base")}" aria-hidden="true">')
        partes.append(
            f'<path d="M{_f(x1)} {_f(y)} V{_f(y + 4)} H{_f(x2)} V{_f(y)}" fill="none" stroke="{_x(color)}" stroke-width="1.5"{guiones}/>'
        )
        partes.append(_texto(cx, y + 16, x.etiqueta, tam=10, color=color, peso=600, clase="cat"))
        partes.append("</g>")
    return _cerrar(partes)


def _acomodar(etiquetas: list[tuple[float, float]], minimo: float, maximo: float, hueco: float = 6) -> list[float]:
    """Centros de etiquetas en fila [(centro deseado, ancho)], de izquierda a derecha: cada una lo más cerca
    de su centro sin salirse de [minimo, maximo] ni encimarse con la vecina (`hueco` entre las dos). Solo se
    mueve la que no cabe. Si todas juntas no caben en el lienzo, se enciman antes que salirse."""
    centros, limite = [], minimo
    for centro, ancho in etiquetas:  # ida: a la derecha de la anterior y dentro por la izquierda
        centros.append(max(centro, limite + ancho / 2))
        limite = centros[-1] + ancho / 2 + hueco
    limite = maximo
    for i in reversed(range(len(centros))):  # vuelta: dentro por la derecha, empujando a las anteriores
        ancho = etiquetas[i][1]
        centros[i] = min(centros[i], limite - ancho / 2)
        limite = centros[i] - ancho / 2 - hueco
    return [max(c, minimo + ancho / 2) for c, (_, ancho) in zip(centros, etiquetas, strict=True)]
