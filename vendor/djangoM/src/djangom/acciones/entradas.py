"""Entradas que comparten las acciones de todos los módulos: el periodo y la página de una lista.

    class ListadoIn(PeriodoIn, PaginaIn):
        q: str = ""

    @accion("ventas.listado", ..., entrada=ListadoIn)
    def listado(usuario, datos):
        periodo, aviso = periodo_y_aviso(datos.parametros(), hoy)       # la misma lectura que la vista
        filas, pagina = paginar(qs, datos)
        return {"ventas": [resumen(v) for v in filas], **pagina}

Toda lista devuelve `total`, `pagina`, `limite`, `siguiente` (el número de la página que sigue, o None) y `ocultas`
(las que quedan después de esta página). Un agente recorre la lista pidiendo `pagina=siguiente` hasta que sea None.
"""

from datetime import date
from typing import Literal

from django.db import models
from pydantic import Field, model_validator

from .registro import Entrada

TOPE = 200  # filas por página: lo que cabe en el contexto de un agente sin desbordarlo


class PeriodoIn(Entrada):
    """Periodo como en las pantallas: a lo más uno de `atajo`, `mes`, `anio` (con `trimestre` opcional) o el rango
    `desde`/`hasta` (un extremo basta). Nunca «últimos N días»."""

    atajo: Literal["este_mes", "mes_pasado", "este_anio", "anio_pasado"] | None = None
    mes: str | None = Field(None, pattern=r"^\d{4}-\d{2}$", description="AAAA-MM.")
    anio: int | None = None
    trimestre: Literal[1, 2, 3, 4] | None = None
    desde: date | None = None
    hasta: date | None = None

    @model_validator(mode="after")
    def _un_periodo(self):
        dados = [self.atajo is not None, self.mes is not None, self.anio is not None,
                 self.desde is not None or self.hasta is not None]  # fmt: skip
        if sum(dados) > 1:
            raise ValueError("Elige un solo periodo: atajo, mes, año o rango.")
        if self.trimestre is not None and self.anio is None:
            raise ValueError("El trimestre necesita su año.")
        return self

    def parametros(self, prefijo: str = "") -> dict:
        """Los parámetros GET equivalentes, para leer el periodo con la misma función que la vista (`periodo_de`,
        `periodo_y_aviso`). Con `prefijo`, como los lee una barra con prefijo («cierre_periodo»)."""
        if self.atajo:
            propios = {"periodo": self.atajo}
        elif self.mes:
            propios = {"periodo": "mes", "mes": self.mes}
        elif self.anio is not None and self.trimestre is not None:
            propios = {"periodo": "trimestre", "anio": str(self.anio), "t": str(self.trimestre)}
        elif self.anio is not None:
            propios = {"periodo": "anio", "anio": str(self.anio)}
        elif self.desde or self.hasta:
            propios = {
                "periodo": "rango",
                "desde": self.desde.isoformat() if self.desde else "",
                "hasta": self.hasta.isoformat() if self.hasta else "",
            }
        else:
            propios = {}
        return {f"{prefijo}_{k}" if prefijo else k: v for k, v in propios.items()}


class PaginaIn(Entrada):
    """Página de una lista. Una acción que quiera otro tamaño por defecto redefine `limite` con el mismo tope."""

    pagina: int = Field(1, ge=1, description="Empieza en 1; la salida dice cuál sigue en `siguiente`.")
    limite: int = Field(50, ge=1, le=TOPE, description="Filas por página.")


def paginar(filas, datos: PaginaIn) -> tuple[list, dict]:
    """La página que pide `datos` de un queryset o una lista ya armada, y su resumen para la salida.

    Con un queryset solo se cuenta si hace falta: una página que no se llenó ya dice cuántas hay."""
    inicio = (datos.pagina - 1) * datos.limite
    pagina = list(filas[inicio : inicio + datos.limite])
    if not isinstance(filas, models.QuerySet):
        total = len(filas)
    elif len(pagina) < datos.limite and (pagina or inicio == 0):
        total = inicio + len(pagina)
    else:
        total = filas.count()
    return pagina, resumen_de_pagina(total, len(pagina), datos)


def resumen_de_pagina(total: int, vistas: int, datos: PaginaIn) -> dict:
    """Para una lista que se pagina por su cuenta (grupos, columnas): lo mismo que devuelve `paginar`."""
    hasta = (datos.pagina - 1) * datos.limite + vistas
    return {
        "total": total,
        "pagina": datos.pagina,
        "limite": datos.limite,
        "siguiente": datos.pagina + 1 if hasta < total else None,
        "ocultas": max(total - hasta, 0),
    }
