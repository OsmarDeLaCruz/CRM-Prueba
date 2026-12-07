"""Barra de periodo: flechas, segmentado de modos y menú, con los enlaces ya armados y sin estado en JS."""

from dataclasses import dataclass, replace
from datetime import date

from djangom.fechas import MESES_CORTOS, fecha_corta

from ._base import MODOS, Opcion, Periodo, limites_de, trimestre_de
from ._lectura import otros_parametros

_ANTERIOR = {
    "mes": "Mes anterior",
    "trimestre": "Trimestre anterior",
    "anio": "Año anterior",
    "rango": "Periodo anterior",
}
_SIGUIENTE = {
    "mes": "Mes siguiente",
    "trimestre": "Trimestre siguiente",
    "anio": "Año siguiente",
    "rango": "Periodo siguiente",
}
_EN_CURSO = {"mes": "Mes en curso", "trimestre": "Trimestre en curso", "anio": "Año en curso", "rango": "En curso"}
_ELIGE = {"mes": "Elige un mes", "trimestre": "Elige un trimestre", "anio": "Elige un año"}


@dataclass(frozen=True)
class FilaMenu:
    anio: int
    celdas: list[Opcion]


@dataclass(frozen=True)
class BarraPeriodo:
    """Todo lo que pinta djangom/periodo/barra.html: enlaces ya armados, sin estado en JS."""

    periodo: Periodo
    anterior: Opcion  # url vacía: desactivada
    siguiente: Opcion
    modos: list[Opcion]  # segmentado Mes / Trimestre / Año / Rango
    menu_titulo: str
    filas: list[FilaMenu]  # menú de mes o de trimestre: una fila por año
    anios: list[Opcion]  # menú de año
    estado: str  # 'Trimestre en curso, al 30 sep' | 'Aún no empieza' | ''

    @property
    def otros(self) -> tuple[tuple[str, str], ...]:
        """Parámetros de la página que el formulario del rango reenvía como campos ocultos."""
        return self.periodo.otros


def _disponible(p: Periodo, hoy: date) -> bool:
    """Ya empezó y cae dentro de los años que acepta el filtro."""
    piso, techo = p.piso, p.techo
    return p.desde <= hoy and piso.year <= p.desde.year and p.hasta.year <= techo.year


def _enlace(p: Periodo, hoy: date, texto: str, titulo: str, on: bool = False) -> Opcion:
    """Celda o flecha: enlace al periodo `p`, o desactivada si aún no empieza o sale de los años válidos."""
    return Opcion(p.sufijo, texto, on, p.url if _disponible(p, hoy) else "", titulo)


def _flecha(periodo: Periodo, vecino: Periodo | None, hacia: str) -> Opcion:
    """Flecha anterior o siguiente: enlace al vecino, o desactivada con el porqué en el título."""
    hoy, modo = periodo.referencia, periodo.modo
    nombres = _ANTERIOR if hacia == "anterior" else _SIGUIENTE
    if vecino is None:
        return Opcion("", "", titulo=f"Un rango sin inicio no tiene {nombres[modo].lower()}")
    destino = str(vecino.desde.year) if modo == "anio" else vecino.etiqueta
    flecha = _enlace(vecino, hoy, "", f"{nombres[modo]}: {destino}")
    if flecha.url:
        return flecha
    if hacia == "anterior":
        return replace(flecha, titulo=f"No hay periodos antes de {periodo.piso.year}")
    if vecino.desde <= hoy:  # ya empezó, pero pasa del último año que acepta el filtro
        return replace(flecha, titulo=f"No hay periodos después de {periodo.techo.year}")
    return replace(flecha, titulo=f"El {_SIGUIENTE[modo].lower()} aún no empieza")


def barra_periodo(periodo: Periodo, params=None, anios=None) -> BarraPeriodo:
    """Arma la barra de periodo. `params` (request.GET) reemplaza los parámetros que el periodo
    guardó; `anios` (p. ej., los años con datos) reemplaza los del menú."""
    if params is not None:
        periodo = replace(periodo, otros=otros_parametros(params, periodo.prefijo))
    hoy = periodo.referencia
    modo = periodo.modo

    ancla = periodo.ancla
    destinos = {
        "mes": periodo._derivar("mes", *limites_de("mes", ancla.year, ancla.month)),
        "trimestre": periodo._derivar("trimestre", *limites_de("trimestre", ancla.year, trimestre_de(ancla))),
        "anio": periodo._derivar("anio", *limites_de("anio", ancla.year)),
        "rango": periodo._derivar("rango", periodo.desde, periodo.hasta, periodo.abierto),
    }
    modos = [
        Opcion(clave, texto, clave == modo, destinos[clave].url, destinos[clave].etiqueta) for clave, texto in MODOS
    ]

    piso = periodo.piso
    lista_anios = sorted({int(a) for a in anios} | {ancla.year}, reverse=True) if anios else periodo.anios_disponibles()
    lista_anios = [a for a in lista_anios if piso.year <= a <= hoy.year] or [hoy.year]
    filas, menu_anios = [], []
    if modo == "mes":
        for a in lista_anios:
            celdas = []
            for m in range(1, 13):
                p = periodo._derivar("mes", *limites_de("mes", a, m))
                celdas.append(_enlace(p, hoy, MESES_CORTOS[m - 1], p.etiqueta, p == periodo))
            filas.append(FilaMenu(a, celdas))
    elif modo == "trimestre":
        for a in lista_anios:
            celdas = []
            for t in range(1, 5):
                p = periodo._derivar("trimestre", *limites_de("trimestre", a, t))
                celdas.append(_enlace(p, hoy, f"T{t}", p.etiqueta, p == periodo))
            filas.append(FilaMenu(a, celdas))
    elif modo == "anio":
        for a in lista_anios:
            p = periodo._derivar("anio", *limites_de("anio", a))
            menu_anios.append(_enlace(p, hoy, str(a), p.etiqueta, p == periodo))

    if periodo.en_curso:
        corte = fecha_corta(hoy, con_anio=periodo.desde.year != periodo.hasta.year)
        estado = f"{_EN_CURSO[modo]}, al {corte}"
    elif periodo.futuro:
        estado = "Aún no empieza"
    else:
        estado = ""
    return BarraPeriodo(
        periodo=periodo,
        anterior=_flecha(periodo, periodo.anterior(), "anterior"),
        siguiente=_flecha(periodo, periodo.siguiente(), "siguiente"),
        modos=modos,
        menu_titulo=_ELIGE.get(modo, ""),
        filas=filas,
        anios=menu_anios,
        estado=estado,
    )
