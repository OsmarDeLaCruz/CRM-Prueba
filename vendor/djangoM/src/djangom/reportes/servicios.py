"""Lo que hace una corrida, sin HTTP: catálogo, una página de filas, las tablas y el archivo. Solo lee."""

from dataclasses import dataclass

from django.db.models import QuerySet

from djangom.acciones.entradas import PaginaIn, paginar
from djangom.exportar import (
    CHUNK_EXPORTE,
    Columna,
    Figura,
    Metadatos,
    Tabla,
    generar_excel,
    generar_pdf,
    nombre_archivo,
)
from djangom.exportar.excel import CONTENT_TYPE as CONTENT_TYPE_EXCEL
from djangom.exportar.pdf import CONTENT_TYPE as CONTENT_TYPE_PDF

from . import nucleo
from .filtros import Contexto, contexto_de, descripcion_de_filtros, formulario_de  # noqa: F401 - API de una interfaz propia
from .indicadores import Grafica

FORMATOS = ("xlsx", "pdf")
VACIO = "Sin datos con estos filtros."
# El lienzo ancho que cabe en una hoja horizontal; el PDF no tiene container queries para elegir uno.
ANCHO_PDF = 1040
COLUMNAS_INDICADORES = (
    ("titulo", "Indicador"), ("texto", "Valor"), ("texto_anterior", "Anterior"), ("texto_cambio", "Cambio"),
)  # fmt: skip


def resumen_de(reporte: nucleo.Reporte) -> dict:
    return {
        "clave": reporte.clave,
        "titulo": reporte.titulo,
        "descripcion": reporte.descripcion,
        "modulo": reporte.modulo,
        "permiso": reporte.permiso_requerido,
        "periodo": reporte.periodo,
        "comparar": reporte.comparar,
    }


def _columnas_json(columnas) -> list[dict]:
    return [{"clave": c.clave, "titulo": c.titulo, "tipo": c.tipo} for c in columnas]


def catalogo(usuario) -> list[dict]:
    """Los reportes que este usuario puede correr, con lo que un agente necesita para pedirlos."""
    return [
        {**resumen_de(r), "filtros": descripcion_de_filtros(r, usuario), "columnas": _columnas_json(r.columnas)}
        for r in nucleo.visibles(usuario)
    ]


def como_dicts(filas, columnas) -> list[dict]:
    """Las filas como {clave de columna: valor crudo}, se declaren como se declaren: lo mismo que lee el exporte."""
    lector = Tabla("", columnas)
    return [{c.clave: lector.valor(f, c) for c in columnas} for f in filas]


def _periodo_json(periodo) -> dict | None:
    return periodo and {"desde": periodo.desde, "hasta": periodo.hasta, "etiqueta": periodo.etiqueta}


def correr(ctx: Contexto, pagina: PaginaIn) -> dict:
    """Una página del reporte con sus indicadores y gráfica, como lo recibe un agente."""
    filas, resumen = paginar(ctx.filas(), pagina)
    grafica = ctx.reporte.grafica(ctx)
    columnas = ctx.columnas
    return {
        **resumen_de(ctx.reporte),
        "periodo": _periodo_json(ctx.periodo),
        "comparable": _periodo_json(ctx.comparable),
        "anterior": _periodo_json(ctx.anterior),
        "texto_comparacion": ctx.texto_comparacion,
        "filtros": ctx.filtros,
        "columnas": _columnas_json(columnas),
        "filas": como_dicts(filas, columnas),
        "indicadores": [i.como_dict() for i in ctx.reporte.indicadores(ctx)],
        "grafica": grafica and {"titulo": grafica.titulo, "tipo": grafica.tipo, "datos": grafica.pares},
        "avisos": ctx.avisos,
        **resumen,
    }


def _tabla_principal(ctx: Contexto, max_filas: int | None) -> Tabla:
    filas = ctx.filas()
    # Sin iterator(), el corte de Tabla no evita que el queryset cargue y retenga todas sus filas (ver CHUNK_EXPORTE).
    if isinstance(filas, QuerySet):
        filas = filas.iterator(chunk_size=CHUNK_EXPORTE)
    return Tabla(
        ctx.reporte.titulo, ctx.columnas, filas, periodo=ctx.periodo, nota=" ".join(ctx.avisos), vacio=VACIO,
        max_filas=max_filas,
    )  # fmt: skip


def _tabla_indicadores(ctx: Contexto, indicadores: list) -> Tabla:
    columnas = [Columna(c, t) for c, t in COLUMNAS_INDICADORES]
    # Con el periodo en curso, «Valor» y «Anterior» abarcan tramos distintos: sin esta nota se leerían como comparables.
    nota = f"Comparación: {ctx.texto_comparacion}." if ctx.texto_comparacion else ""
    return Tabla("Indicadores", columnas, [i.como_dict() for i in indicadores], nota=nota)


def _tabla_de_grafica(grafica: Grafica) -> Tabla:
    columnas = [Columna("etiqueta", "Etiqueta"), Columna("valor", "Valor", "decimal")]
    return Tabla(f"Datos de la gráfica: {grafica.titulo}", columnas, grafica.pares)


def _extras(ctx: Contexto, indicadores: list, grafica: Grafica | None) -> list[Tabla]:
    salida = [_tabla_indicadores(ctx, indicadores)] if indicadores else []
    if grafica is not None and grafica.datos:
        salida.append(_tabla_de_grafica(grafica))
    return salida


def tablas(ctx: Contexto, max_filas: int | None = None) -> list[Tabla]:
    """El reporte como tablas de `djangom.exportar`: la principal y, si los hay, indicadores y datos de la gráfica."""
    extras = _extras(ctx, ctx.reporte.indicadores(ctx), ctx.reporte.grafica(ctx))
    return [_tabla_principal(ctx, max_filas), *extras]


@dataclass(frozen=True)
class Archivo:
    nombre: str
    content_type: str
    contenido: bytes
    filas: int
    recortado: bool
    aviso: str


def _metadatos(ctx: Contexto) -> Metadatos:
    usuario = ctx.usuario
    return Metadatos(por=usuario.get_full_name() or usuario.get_username(), filtros=ctx.etiquetas)


def exportar(ctx: Contexto, formato: str, max_filas: int | None = None) -> Archivo:
    """El archivo del reporte. En Excel, los datos de la gráfica van en su hoja (el libro no lleva SVG); en PDF, la
    gráfica dibujada arriba y los indicadores antes de la tabla. Sin el extra, `DependenciaFaltante`."""
    if formato not in FORMATOS:
        raise ValueError(f"Formato desconocido: {formato!r} (válidos: {', '.join(FORMATOS)})")
    principal = _tabla_principal(ctx, max_filas)
    indicadores = ctx.reporte.indicadores(ctx)
    grafica = ctx.reporte.grafica(ctx)
    if formato == "xlsx":
        contenido = generar_excel([principal, *_extras(ctx, indicadores, grafica)], metadatos=_metadatos(ctx))
        tipo = CONTENT_TYPE_EXCEL
    else:
        figuras = [Figura(grafica.titulo, grafica.svg(ANCHO_PDF), grafica.nota)] if grafica and grafica.datos else []
        lista = [_tabla_indicadores(ctx, indicadores), principal] if indicadores else [principal]
        contenido = generar_pdf(lista, titulo=ctx.reporte.titulo, figuras=figuras, metadatos=_metadatos(ctx))
        tipo = CONTENT_TYPE_PDF
    nombre = nombre_archivo(ctx.reporte.titulo, formato, ctx.periodo)
    return Archivo(nombre, tipo, contenido, len(principal.filas), principal.cortada, principal.aviso_de_corte)
