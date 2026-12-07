"""Vistas de una hoja: la página, guardar una celda, cambiar varias filas, opciones de una FK y exportar a Excel.

Las monta `Hoja.urls()`; cada vista crea la hoja y revisa sesión y permiso del módulo (`permisos.vistas.revisar`, o
solo la sesión si la hoja no tiene `modulo`). Las acciones responden JSON para `djangomUi.enviarJSON` (hoja.js):

- celda, 200: {ok, valor, texto}; 400: {ok: false, error} (el valor no sirve: hoja.js lo deja en la celda);
  409: {ok: false, conflicto, error, valor, texto} (alguien más lo cambió desde que se cargó la página);
  403: no puede cambiar ese campo de esa fila; 404: la fila no es suya o ya no existe.
- masivo con `previa=1`: {ok, previa, cambiarian, sin_permiso, no_encontradas} para la confirmación; sin `previa`,
  todo o nada: {ok, mensaje, cambiadas: [{pk, valor, texto}], sin_permiso} o 400 con `filas` que no aceptaron.
"""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import render
from django.urls import path, reverse
from django.views.decorators.http import require_GET, require_POST

from djangom.conf import ajuste
from djangom.periodo import CLAVES_PERIODO
from djangom.web.middleware import respuesta_sin_sesion
from djangom.web.vistas import paginar

from . import operaciones
from .hoja import DECLARADAS, mensajes, sin_parametros

PLANTILLA = "djangom/hoja/hoja.html"
MAX_OPCIONES = 20


def _error(mensaje: str, estado: int, **datos) -> JsonResponse:
    return JsonResponse({"ok": False, "error": mensaje, **datos}, status=estado)


def _revisar(request, hoja, nivel: str):
    """None si puede entrar; si no, la respuesta (login o 401 sin sesión, 403 sin el nivel del módulo)."""
    if not request.user.is_authenticated:
        return respuesta_sin_sesion(request)
    if hoja.modulo:
        from djangom.permisos.vistas import revisar

        return revisar(request, hoja.modulo, nivel)
    return None


def _vista(clase, funcion, nivel: str):
    def vista(request, *args, **kwargs):
        hoja = clase()
        respuesta = _revisar(request, hoja, nivel)
        return respuesta if respuesta is not None else funcion(request, hoja, *args, **kwargs)

    vista.__name__ = f"{clase.__name__}_{funcion.__name__}"
    return vista


def patrones(clase) -> list:
    return [
        path("", _vista(clase, pagina, "ver"), name="hoja"),
        path("celda/<str:pk>/<str:campo>/", _vista(clase, celda, "editar"), name="celda"),
        path("masivo/", _vista(clase, masivo, "editar"), name="masivo"),
        path("opciones/<str:campo>/", _vista(clase, opciones, "ver"), name="opciones"),
        path("exportar/", _vista(clase, exportar, "ver"), name="exportar"),
    ]


def _urls(request) -> dict:
    ns = request.resolver_match.namespace
    return {
        "hoja": reverse(f"{ns}:hoja"),
        "celda": reverse(f"{ns}:celda", args=["__pk__", "__campo__"]),
        "masivo": reverse(f"{ns}:masivo"),
        "opciones": reverse(f"{ns}:opciones", args=["__campo__"]),
        "exportar": reverse(f"{ns}:exportar"),
    }


def _editores(hoja) -> dict:
    """Lo que hoja.js necesita de cada columna editable para armar su editor (json_script en la página)."""
    editores = {}
    for c in hoja.lista_columnas:
        if not c.editable:
            continue
        datos = {"editor": c.editor, "titulo": c.titulo, "vacio": c.acepta_vacio, "masiva": c.masiva}
        if c.editor in ("opcion", "si_no"):
            datos["opciones"] = c.opciones()
        if c.editor == "texto" and getattr(c.modelo_campo, "max_length", None):
            datos["max"] = c.modelo_campo.max_length
        editores[c.campo] = datos
    return editores


def _fila(hoja, usuario, objeto, escribe: bool) -> dict:
    celdas = []
    for c in hoja.lista_columnas:
        editable = escribe and c.editable and hoja.puede_editar(usuario, objeto, c.campo)
        celdas.append({"columna": c, "texto": c.texto(objeto), "crudo": c.crudo(objeto), "editable": editable})
    url = hoja.url_detalle(objeto) if hoja.url_detalle is not None else ""
    return {"pk": objeto.pk, "titulo": str(objeto), "celdas": celdas, "url": url}


@require_GET
def pagina(request, hoja):
    qs, estado = hoja.filtrar(request.user, request.GET)
    pagina = paginar(request, qs, hoja.por_pagina)
    escribe = hoja.puede_escribir(request.user)
    columnas = hoja.lista_columnas
    sin_pagina = sin_parametros(request.GET, ["pagina"])
    sin_orden = sin_parametros(request.GET, ["pagina", "orden"])
    encabezados = []
    for c in columnas:
        orden = ""
        if c.campo in hoja.ordenables():
            siguiente = f"-{c.campo}" if estado.orden == c.campo else c.campo
            orden = f"{sin_orden}&orden={siguiente}" if sin_orden else f"orden={siguiente}"
        sentido = "ascending" if estado.orden == c.campo else "descending" if estado.orden == f"-{c.campo}" else ""
        encabezados.append({"columna": c, "url_orden": orden, "sentido": sentido})
    sin_periodo = sin_parametros(request.GET, ["pagina", *CLAVES_PERIODO])
    editores = _editores(hoja) if escribe else {}
    masivo = any(d["masiva"] for d in editores.values())
    con_detalle = hoja.url_detalle is not None
    contexto = {
        "plantilla_base": ajuste("PLANTILLA_BASE", "djangom/base.html"),
        "hoja": hoja,
        "estado": estado,
        "periodo": estado.periodo,
        "filtros": [{"filtro": f, "valor": v, "opciones": o} for f, v, o in estado.filtros],
        "encabezados": encabezados,
        "filas": [_fila(hoja, request.user, o, escribe) for o in pagina.object_list],
        "pagina": pagina,
        "paginas": _paginas(pagina, sin_pagina),
        "qs": sin_pagina,
        "sin_periodo": sin_periodo,
        "con_periodo": f"{sin_periodo}&periodo=este_mes" if sin_periodo else "periodo=este_mes",
        "urls": _urls(request),
        "editores": editores,
        "masivo": masivo,
        "con_detalle": con_detalle,
        # Columnas en caracteres, más la de casillas (4) y la de «Abrir» (8): el mínimo de la tabla de layout fijo.
        "ancho_total": sum(c.ancho for c in columnas) + (4 if masivo else 0) + (8 if con_detalle else 0),
    }
    return render(request, PLANTILLA, contexto)


def _paginas(pagina, sin_pagina: str) -> dict | None:
    """Los enlaces de página: la primera, la última, dos alrededor de la actual, y anterior y siguiente."""
    total = pagina.paginator.num_pages
    if total <= 1:
        return None

    def qs(n: int) -> str:
        return f"{sin_pagina}&pagina={n}" if sin_pagina else f"pagina={n}"

    actual = pagina.number
    numeros, previo = [], 0
    for n in sorted({1, total, *range(max(1, actual - 2), min(total, actual + 2) + 1)}):
        if n - previo > 1:
            numeros.append({"hueco": True})
        numeros.append({"numero": n, "qs": qs(n), "actual": n == actual})
        previo = n
    return {
        "numeros": numeros,
        "anterior": qs(actual - 1) if pagina.has_previous() else "",
        "siguiente": qs(actual + 1) if pagina.has_next() else "",
    }


def _operar(request, hoja, verbo: str, datos: dict, directo):
    """Por el ejecutor si la hoja tiene acciones (la misma revisión y bitácora que un agente); si no, directo. Devuelve
    lo de la operación o lanza lo mismo en los dos caminos: ValidationError, Http404, NoPuede o Conflicto."""
    nombre = DECLARADAS.nombre(type(hoja), verbo)
    if nombre is None:
        with transaction.atomic():
            return directo()
    from djangom import acciones

    try:
        return acciones.ejecutar(nombre, request.user, datos).valor
    except acciones.NoEncontrado:
        raise Http404("Fila no encontrada") from None
    except acciones.SinPermiso as error:
        causa = error.__cause__
        raise causa if isinstance(causa, operaciones.NoPuede) else operaciones.NoPuede(error.mensaje) from None
    except acciones.ReglaDeNegocio as error:
        causa = error.__cause__
        if isinstance(causa, ValidationError | operaciones.Conflicto):
            raise causa from None
        raise ValidationError(error.mensaje) from None
    except acciones.EntradaInvalida as error:
        raise ValidationError(" ".join(e["mensaje"] for e in error.errores) or error.mensaje) from None


@require_POST
def celda(request, hoja, pk, campo):
    """Guarda una celda. Si llega `original` (el valor con que se pintó) y la fila ya tiene otro, responde 409 con el
    actual y no guarda: dos personas en la misma celda no se pisan sin saberlo."""
    if hoja.columna(campo) is None:
        return _error("Esa columna no existe.", 400)
    texto = request.POST.get("valor", "")
    original = request.POST.get("original") if "original" in request.POST else None
    datos = {"id": pk, "campo": campo, "valor": texto, "original": original}
    try:
        hecho = _operar(
            request, hoja, "editar_celda", datos,
            lambda: operaciones.celda(hoja, request.user, pk, campo, texto, original),
        )  # fmt: skip
    except operaciones.NoPuede as error:
        return _error(str(error), 403)
    except operaciones.Conflicto as error:
        return _error(str(error), 409, conflicto=True, valor=error.valor, texto=error.texto)
    except ValidationError as error:
        return _error(mensajes(error, campo), 400)
    return JsonResponse({"ok": True, "valor": hecho["valor"], "texto": hecho["texto"]})


@require_POST
def masivo(request, hoja):
    """«Cambiar <campo> a <valor>» en las filas elegidas. Las ajenas no se nombran (no se confirma que existan); las
    que el usuario ve pero no puede cambiar se reportan por nombre y no detienen a las demás."""
    campo = request.POST.get("campo", "")
    texto = request.POST.get("valor", "")
    ids = request.POST.getlist("ids")
    previa = request.POST.get("previa") == "1"
    datos = {"campo": campo, "valor": texto, "ids": ids}
    try:
        hecho = _operar(
            request, hoja, "previa_varios" if previa else "editar_varios", datos,
            lambda: operaciones.masivo(hoja, request.user, campo, texto, ids, previa=previa),
        )  # fmt: skip
    except operaciones.NoPuede as error:
        return _error(str(error), 403, **error.datos)
    except operaciones.FallaMasiva as error:
        return _error(error.texto, 400, filas=error.filas)
    except ValidationError as error:
        return _error(mensajes(error, campo), 400)
    return JsonResponse({"ok": True, **hecho})


@require_GET
def opciones(request, hoja, campo):
    """Opciones del editor de una FK: hasta MAX_OPCIONES que coinciden con `q` (sin acentos)."""
    from djangom.texto import buscar, con_campos_busqueda

    columna = hoja.columna(campo)
    if columna is None or columna.editor != "fk" or not columna.editable:
        return _error("Esa columna no tiene opciones.", 400)
    qs = hoja.opciones_fk(campo, request.user)
    q = (request.GET.get("q") or "").strip()[:100]
    if q and columna.buscar_en:
        qs = buscar(qs, q, con_campos_busqueda(qs.model, columna.buscar_en))
    filas = [{"valor": str(o.pk), "texto": str(o)} for o in qs[:MAX_OPCIONES]]
    return JsonResponse({"ok": True, "opciones": filas, "vacio": columna.acepta_vacio})


@require_GET
def exportar(request, hoja):
    """Todo lo filtrado (no solo la página) a Excel, con los filtros en la hoja de metadatos."""
    from djangom.exportar import DependenciaFaltante, Metadatos, respuesta_excel

    tabla, estado = hoja.tabla(request.user, request.GET)
    usuario = request.user
    por = usuario.get_full_name() or usuario.get_username()
    try:
        return respuesta_excel(
            tabla,
            hoja.titulo or "Hoja",
            periodo=estado.periodo,
            metadatos=Metadatos(por=por, filtros=estado.descripcion()),
        )
    except DependenciaFaltante as error:
        return HttpResponse(str(error), status=503, content_type="text/plain; charset=utf-8")
