"""Lectura del periodo de los parámetros GET: una sola función que nunca falla.

Formatos que acepta (todos con prefijo opcional, `ult_mes`, `ult_desde`…):
- periodo=mes&mes=YYYY-MM, o periodo=mes&mes=9&anio=2026 (los dos selectores del filtro, D19)
- periodo=trimestre&anio=2026&t=3 (t de 1 a 4)
- periodo=anio&anio=2026
- periodo=rango&desde=YYYY-MM-DD&hasta=YYYY-MM-DD (cualquiera de las dos puede faltar: rango abierto)
- periodo=mes_pasado, o atajo=mes_pasado (este_mes, mes_pasado, este_anio, anio_pasado)
- sin `periodo`: mes=YYYY-MM gana sobre desde/hasta, y los dos sobre atajo
Lo que no es una fecha válida dentro de `limites()` se ignora como si no viniera, con `aviso`. Un rango
de más del tope se acota a los años del tope que terminan en su fin, también con `aviso`.
"""

import re
from dataclasses import replace
from datetime import date

from django.utils import timezone

from ._base import (
    ATAJOS,
    CLAVES_PERIODO,
    NO_VIAJAN,
    Periodo,
    acotar,
    limites_de,
    periodo_atajo,
    trimestre_de,
)
from ._limites import limites

_DEFECTOS_DE_MODO = ("mes", "trimestre", "anio")


def _fecha(texto: str) -> date | None:
    try:
        return date.fromisoformat(texto) if texto else None
    except (TypeError, ValueError):
        return None


def _entero_entre(valor: str, minimo: int, maximo: int) -> int | None:
    """Entero ASCII dentro de [minimo, maximo]; si no, None ('²', '3.5' y '99999999999' incluidos).

    Solo hasta 4 dígitos: un año de 2^31 o más desbordaba date() con OverflowError (H31).
    """
    if not re.fullmatch(r"[0-9]{1,4}", valor):
        return None
    numero = int(valor)
    return numero if minimo <= numero <= maximo else None


def otros_parametros(datos, prefijo: str = "") -> tuple[tuple[str, str], ...]:
    """Los parámetros de la página que no son de este periodo (QueryDict o dict), en orden.

    Los de un periodo con otro prefijo sí viajan: dos filtros de periodo conviven en la misma página.
    """
    propias = {f"{prefijo}_{c}" if prefijo else c for c in CLAVES_PERIODO} | NO_VIAJAN
    if hasattr(datos, "lists"):
        pares = [(k, v) for k, valores in datos.lists() for v in valores]
    else:
        pares = [
            (k, v) for k, valor in dict(datos).items() for v in (valor if isinstance(valor, list | tuple) else [valor])
        ]
    return tuple((str(k), str(v)) for k, v in pares if k not in propias and v is not None)


# Nombre de Creativo (`periodo_de`, no el `periodo_desde_parametros` de cimejal): su par `periodo_y_aviso` trae N43.
def periodo_de(
    datos, hoy: date | None = None, *, prefijo: str = "", defecto: str | None = "este_mes"
) -> Periodo | None:
    """Lee el periodo de un QueryDict (o dict). Nunca falla: lo inválido se ignora con `aviso`.

    Sin parámetros, `defecto`: un atajo ("este_mes"…), un modo ("mes", "trimestre", "anio": el que contiene
    a hoy) o None (sin periodo). Si todo se ignoró y no hay `defecto`, no queda Periodo que lleve el aviso:
    para eso, `periodo_y_aviso`. El Periodo guarda `hoy`, el prefijo y los demás parámetros de la página.
    """
    return periodo_y_aviso(datos, hoy, prefijo=prefijo, defecto=defecto)[0]


def periodo_y_aviso(
    datos, hoy: date | None = None, *, prefijo: str = "", defecto: str | None = "este_mes"
) -> tuple[Periodo | None, str]:
    """`periodo_de` y, aparte, por qué se ignoró algo. Para las listas sin periodo por defecto: con
    `?pago_mes=1999-01` la lista queda sin filtro (None), pero la pantalla tiene que decir que lo quitó (N43)."""
    if defecto is not None and defecto not in dict(ATAJOS) and defecto not in _DEFECTOS_DE_MODO:
        raise ValueError(f"defecto={defecto!r}: usa un atajo, 'mes', 'trimestre', 'anio' o None.")
    hoy = hoy or timezone.localdate()
    piso, techo = limites(hoy)
    base = {"hoy": hoy, "prefijo": prefijo, "otros": otros_parametros(datos, prefijo)}
    ignorada = False

    def valor(nombre: str) -> str:
        return str(datos.get(f"{prefijo}_{nombre}" if prefijo else nombre) or "").strip()

    def anio_pedido() -> int:
        """El año del selector, o el de hoy si no vino o no sirve (y entonces se avisa)."""
        nonlocal ignorada
        texto = valor("anio")
        anio = _entero_entre(texto, piso.year, techo.year)
        ignorada = ignorada or bool(texto and anio is None)
        return anio or hoy.year

    def listo(periodo: Periodo | None, aviso_tope: str = "") -> tuple[Periodo | None, str]:
        avisos = (
            [f"Se ignoró una fecha fuera de rango: elige una entre {piso.year} y {techo.year}."] if ignorada else []
        )
        aviso = " ".join([*avisos, aviso_tope] if aviso_tope else avisos)
        if periodo is None:
            return None, aviso
        return replace(periodo, **base, aviso=aviso), aviso

    pedido = valor("periodo")
    if pedido in dict(ATAJOS):
        return listo(periodo_atajo(pedido, hoy))
    if pedido == "trimestre":
        t = _entero_entre(valor("t"), 1, 4) or trimestre_de(hoy)  # t inválido: el trimestre de hoy, sin aviso
        return listo(Periodo(*limites_de("trimestre", anio_pedido(), t), "trimestre"))
    if pedido == "anio":
        return listo(Periodo(*limites_de("anio", anio_pedido()), "anio"))

    if pedido != "rango":
        texto = valor("mes")
        if texto:
            completo = re.fullmatch(r"(\d{4})-(\d{2})", texto)
            if completo:
                anio, numero = int(completo.group(1)), int(completo.group(2))
                if piso.year <= anio <= techo.year and 1 <= numero <= 12:
                    return listo(Periodo(*limites_de("mes", anio, numero), "mes"))
            elif numero := _entero_entre(texto, 1, 12):
                return listo(Periodo(*limites_de("mes", anio_pedido(), numero), "mes"))
            ignorada = True

    if pedido != "mes":
        textos = valor("desde"), valor("hasta")
        desde, hasta = (f if f and piso <= f <= techo else None for f in map(_fecha, textos))
        ignorada = ignorada or any(t and not f for t, f in zip(textos, (desde, hasta), strict=True))
        if desde == piso and hasta:
            desde = None  # el piso con Hasta es «sin inicio»: así vuelve el formulario cuando solo se dio Hasta
        if desde and hasta:
            desde, hasta = min(desde, hasta), max(desde, hasta)
            inicio, aviso_tope = acotar(desde, hasta)
            return listo(Periodo(inicio, hasta, "rango"), aviso_tope)
        if hasta:
            # Sin inicio es «todo lo registrado»: no se acota, el piso ya es el límite.
            return listo(Periodo(piso, hasta, "rango", abierto="hasta"))
        if desde:
            fin = max(desde, hoy)
            inicio, aviso_tope = acotar(desde, fin)
            return listo(Periodo(inicio, fin, "rango", abierto="desde"), aviso_tope)

    atajo = valor("atajo")
    if atajo in dict(ATAJOS):
        return listo(periodo_atajo(atajo, hoy))
    if pedido == "mes":  # pidió un mes y no se entendió cuál: el de hoy
        return listo(Periodo(*limites_de("mes", hoy.year, hoy.month), "mes"))
    if defecto is None:
        return listo(None)
    if defecto in _DEFECTOS_DE_MODO:
        return listo(
            Periodo(*limites_de(defecto, hoy.year, hoy.month if defecto == "mes" else trimestre_de(hoy)), defecto)
        )
    return listo(periodo_atajo(defecto, hoy))
