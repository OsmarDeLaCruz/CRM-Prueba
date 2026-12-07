"""Acciones de reportes: lo que una persona ve y descarga, para que un agente lo haga igual. Todas leen.

`reportes.correr` y `reportes.exportar` exigen además el permiso del reporte pedido, y corren con el mismo `contexto_de`
que la vista: mismos filtros, mismas reglas, mismas filas. Un filtro que el reporte no declara es un error (en la
pantalla se ignora porque una URL lleva parámetros ajenos; un agente que lo manda cree que filtró).
"""

import base64
from typing import Any, Literal

from django.core.exceptions import ValidationError
from pydantic import Field

from djangom import contexto
from djangom.acciones import Efecto, NoEncontrado, PaginaIn, PeriodoIn, accion, paginar
from djangom.conf import ajuste
from djangom.exportar import DependenciaFaltante

from . import nucleo, servicios

SIN_ACCION = {
    "como_dicts": "lectura interna: ya van así las filas de reportes.correr",
    "contexto_de": "lo arman reportes.correr y reportes.exportar con sus filtros",
    "descripcion_de_filtros": "va como `filtros` en reportes.catalogo",
    "formulario_de": "pinta los filtros en una pantalla; un agente los lee de reportes.catalogo",
    "resumen_de": "bloque de reportes.catalogo y de reportes.correr",
    "tablas": "bloque de reportes.exportar: las tablas de un archivo",
}


def _permiso_del_reporte(usuario, objeto, datos) -> str:
    """Sin datos, el mínimo. Un reporte que no existe no pide más: lo responde NoEncontrado dentro de la acción."""
    if datos is None:
        return nucleo.VER
    try:
        return nucleo.obtener(datos.reporte).permiso_requerido
    except nucleo.ReporteDesconocido:
        return nucleo.VER


class FiltradoIn(PeriodoIn):
    reporte: str = Field(description="Clave del reporte; las válidas las da reportes.catalogo.")
    filtros: dict[str, Any] = Field(default_factory=dict, description="Los filtros del reporte, por su clave.")


class CorrerIn(FiltradoIn, PaginaIn):
    pass


class ExportarIn(FiltradoIn):
    formato: Literal["xlsx", "pdf"] = "xlsx"


def _contexto(usuario, datos: FiltradoIn) -> servicios.Contexto:
    try:
        reporte = nucleo.obtener(datos.reporte)
    except nucleo.ReporteDesconocido as error:
        raise NoEncontrado(str(error)) from None
    sobran = set(datos.filtros) - set(reporte.campos(usuario))
    if sobran:
        raise ValidationError({c: "Este reporte no tiene ese filtro." for c in sorted(sobran)})
    if reporte.contaminado:
        contexto.contaminar()
    return servicios.contexto_de(reporte, {**datos.parametros(), **datos.filtros}, usuario)


@accion("reportes.catalogo", permiso=nucleo.VER, efecto=Efecto.LEE, entrada=PaginaIn, servicio=servicios.catalogo)
def catalogo(usuario, datos):
    """Los reportes que puedes correr: clave, periodo, filtros con sus opciones y columnas."""
    pagina, resumen = paginar(servicios.catalogo(usuario), datos)
    return {"reportes": pagina, **resumen}


@accion("reportes.correr", permiso=_permiso_del_reporte, efecto=Efecto.LEE, entrada=CorrerIn, servicio=servicios.correr)
def correr(usuario, datos):
    """Una página de un reporte con sus indicadores y su gráfica. Lee `total` y `ocultas`: pide otra página o acota."""
    return servicios.correr(_contexto(usuario, datos), datos)


@accion("reportes.exportar", permiso=_permiso_del_reporte, efecto=Efecto.LEE, entrada=ExportarIn,
        errores=(DependenciaFaltante,), servicio=servicios.exportar)  # fmt: skip
def exportar(usuario, datos):
    """El reporte como archivo Excel o PDF, en base64. Mira `recortado`: si es true, acota los filtros o el periodo."""
    archivo = servicios.exportar(_contexto(usuario, datos), datos.formato, ajuste("REPORTES_ACCION_MAX_FILAS", 5000))
    return {
        "nombre": archivo.nombre,
        "content_type": archivo.content_type,
        "bytes": len(archivo.contenido),
        "filas": archivo.filas,
        "recortado": archivo.recortado,
        "aviso": archivo.aviso,
        "contenido_base64": base64.b64encode(archivo.contenido).decode("ascii"),
    }
