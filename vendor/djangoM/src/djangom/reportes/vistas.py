"""Vistas de referencia: catálogo y detalle de un reporte, con sus descargas (`?formato=xlsx|pdf`)."""

from django.http import Http404, HttpResponse
from django.shortcuts import render

from djangom.conf import ajuste
from djangom.exportar import DependenciaFaltante
from djangom.exportar.respuesta import descarga
from djangom.exportar.tabla import texto
from djangom.periodo import barra_periodo
from djangom.permisos import registro as registro_permisos
from djangom.permisos import requiere
from djangom.permisos.vistas import revisar
from djangom.web.vistas import paginar

from . import nucleo, servicios
from .filtros import FiltrosInvalidos


def _grupos(reportes) -> list[tuple[str, list]]:
    grupos: dict[str, list] = {}
    for r in reportes:
        grupos.setdefault(r.modulo, []).append(r)
    modulos = registro_permisos.modulos
    return [(modulos[m].nombre if m in modulos else m, lista) for m, lista in grupos.items()]


@requiere(nucleo.VER)
def catalogo(request):
    return render(request, "djangom/reportes/catalogo.html", {"grupos": _grupos(nucleo.visibles(request.user))})


def _renglones(filas, columnas) -> list[list[dict]]:
    return [
        [{"titulo": c.titulo, "texto": texto(fila[c.clave], c), "cifra": c.numerica} for c in columnas]
        for fila in servicios.como_dicts(filas, columnas)
    ]


def _pantalla(request, reporte, ctx) -> dict:
    """La corrida ya validada, lista para la plantilla: de las filas solo se trae la página que se ve."""
    columnas = ctx.columnas
    pagina = paginar(request, ctx.filas(), ajuste("REPORTES_POR_PAGINA", 50))
    grafica = reporte.grafica(ctx)
    return {
        "ctx": ctx,
        "columnas": columnas,
        "pagina": pagina,
        "renglones": _renglones(pagina.object_list, columnas),
        "indicadores": reporte.indicadores(ctx),
        "grafica": grafica,
        "grafica_svg": grafica.adaptable() if grafica else "",
        "avisos": [a for a in ctx.avisos if ctx.periodo is None or a != ctx.periodo.aviso],
    }


@requiere(nucleo.VER)
def detalle(request, clave):
    try:
        reporte = nucleo.obtener(clave)
    except nucleo.ReporteDesconocido:
        raise Http404 from None
    negado = revisar(request, reporte.permiso_requerido)
    if negado is not None:
        return negado
    datos = request.GET.copy()
    formato = datos.pop("formato", [""])[-1]
    datos.pop("pagina", None)  # no viaja en la barra de periodo: otro periodo vuelve a la primera página
    contexto = {"reporte": reporte, "consulta": datos.urlencode()}
    try:
        ctx = servicios.contexto_de(reporte, datos, request.user)
    except FiltrosInvalidos as error:
        contexto.update(form=error.form, periodo=error.periodo, invalido=True)
        if error.periodo:
            contexto["barra"] = barra_periodo(error.periodo, datos)
        return render(request, "djangom/reportes/detalle.html", contexto, status=400)
    if formato in servicios.FORMATOS:
        try:
            archivo = servicios.exportar(ctx, formato)
        except DependenciaFaltante as error:
            return HttpResponse(str(error), status=503, content_type="text/plain; charset=utf-8")
        return descarga(archivo.contenido, archivo.nombre, archivo.content_type)
    contexto.update(_pantalla(request, reporte, ctx))
    contexto.update(form=servicios.formulario_de(reporte, request.user, datos), periodo=ctx.periodo)
    if ctx.periodo:
        contexto["barra"] = barra_periodo(ctx.periodo, datos)
    return render(request, "djangom/reportes/detalle.html", contexto)
