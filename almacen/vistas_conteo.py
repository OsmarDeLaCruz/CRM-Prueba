"""Inventario físico con djangom.inventario.Conteo: lista, abrir un conteo, captura rápida por clave (Enter registra,
sirve en tableta), quitar un conteo, diferencias con Excel y cerrar (aplica los ajustes) o cancelar.
El conteo congela la existencia al abrirse y el ajuste corrige solo la diferencia contada. Cada conteo es del almacén
de una empresa: con empresa activa se ven y se abren solo los suyos; con «Todas», abrir uno pide elegir la empresa."""

from urllib.parse import urlencode

from django.core.exceptions import ValidationError
from django.db.models import Count, F, Q
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.views.decorators.http import require_POST
from djangom.auditoria import historial
from djangom.exportar import Columna, Metadatos, Tabla, respuesta_excel
from djangom.inventario import servicios as inventario
from djangom.inventario.models import Conteo
from djangom.permisos import requiere
from djangom.texto import buscar
from djangom.web.vistas import errores_de, paginar, responder

from nucleo.empresa import empresa_activa

from . import fichas, servicios
from .forms_inventario import CancelarConteoForm, CapturaForm, ConteoNuevoForm, FiltroConteos
from .vistas_comun import almacen_activo, mensaje_de, permisos_de, quien, sin_pagina
from .vistas_inventario import claves_datalist

VISTAS = [("contadas", "Contadas"), ("diferencias", "Con diferencia"), ("sin_contar", "Sin contar"), ("todas", "Todas")]


def _de_la_empresa(request, qs):
    almacen = almacen_activo(request)
    return qs.filter(almacen=almacen) if almacen is not None else qs


def _conteo(request, pk) -> Conteo:
    return get_object_or_404(_de_la_empresa(request, Conteo.objects.all()), pk=pk)


def _conteos(request):
    contadas = Q(partidas__contado__isnull=False)
    qs = _de_la_empresa(request, Conteo.objects.select_related("almacen__razon_social", "creado_por"))
    return qs.annotate(
        n_partidas=Count("partidas"), n_contadas=Count("partidas", filter=contadas),
        n_diferencias=Count("partidas", filter=contadas & ~Q(partidas__contado=F("partidas__sistema"))),
    )  # fmt: skip


def filtrar(qs, consulta):
    filtro = FiltroConteos(consulta or None)
    estado = filtro.cleaned_data.get("estado") if filtro.is_valid() else ""
    return filtro, (qs.filter(estado=estado) if estado else qs)


def contar(request, consulta) -> int:
    """Número de una pestaña de vistas: sin las anotaciones de la lista, que no cambian cuántos son."""
    return filtrar(_de_la_empresa(request, Conteo.objects.all()), consulta)[1].count()


@requiere("inventario.ver")
def conteos(request):
    plantilla = "almacen/conteo/lista.html"
    form = ConteoNuevoForm(request.POST or None, empresa=empresa_activa(request))
    filtro, qs = filtrar(_conteos(request), request.GET)
    contexto = {"pagina": paginar(request, qs.order_by("-creado", "-pk"), 25), "puede": permisos_de(request),
                "query": urlencode(sin_pagina(request)), "filtro": filtro}  # fmt: skip
    if request.method != "POST":
        return render(request, plantilla, {"form": form, **contexto})
    if not contexto["puede"]["editar"]:
        return responder(request, reverse("almacen:conteos"), "No puedes abrir conteos.", ok=False)
    if form.is_valid():
        try:
            conteo = inventario.crear_conteo(servicios.almacen_de(form.cleaned_data["empresa"]), usuario=request.user,
                                             notas=form.cleaned_data["notas"])  # fmt: skip
        except ValidationError as error:
            form.add_error(None, error)
        else:
            return responder(request, reverse("almacen:conteo", args=[conteo.pk]), f"Conteo {conteo.folio} abierto.")
    return responder(request, reverse("almacen:conteos"), errores_de(form), ok=False, form=form, plantilla=plantilla,
                     contexto=contexto)  # fmt: skip


def _partidas(conteo, vista, q):
    qs = conteo.partidas.select_related("producto")
    if vista == "contadas":
        qs = qs.filter(contado__isnull=False)
    elif vista == "diferencias":
        qs = qs.filter(contado__isnull=False).exclude(contado=F("sistema"))
    elif vista == "sin_contar":
        qs = qs.filter(contado__isnull=True)
    return buscar(qs, q, ["producto__codigo", "producto__nombre"]).order_by("producto__codigo")


@requiere("inventario.ver")
def conteo(request, pk):
    conteo = get_object_or_404(_conteos(request).select_related("cerrado_por"), pk=pk)
    vista = request.GET.get("vista") if request.GET.get("vista") in dict(VISTAS) else "contadas"
    partidas = _partidas(conteo, vista, request.GET.get("q", ""))
    if request.GET.get("exportar") == "xlsx":
        filas = [{"clave": p.producto.codigo, "descripcion": p.producto.nombre, "sistema": p.sistema,
                  "contado": p.contado, "diferencia": p.diferencia} for p in partidas]  # fmt: skip
        cantidad = {"tipo": "decimal", "decimales": 4}
        columnas = [Columna("clave", "Clave"), Columna("descripcion", "Descripción", ancho=40),
                    Columna("sistema", "Sistema", **cantidad), Columna("contado", "Contado", **cantidad),
                    Columna("diferencia", "Diferencia", **cantidad)]  # fmt: skip
        tabla = Tabla(f"Conteo {conteo.folio}", columnas, filas, subtitulo=conteo.notas, hoja="Conteo")
        return respuesta_excel(tabla, f"Conteo {conteo.folio}", metadatos=Metadatos(por=quien(request)))
    filtros = sin_pagina(request)
    return render(request, "almacen/conteo/detalle.html", {
        "conteo": conteo, "pagina": paginar(request, partidas, 50), "vista": vista, "vistas": VISTAS,
        "q": request.GET.get("q", ""), "query": urlencode(filtros), "puede": permisos_de(request),
        "captura": CapturaForm(), "cancelar": CancelarConteoForm(), "claves": claves_datalist(),
        "movidos": len(inventario.movidos_desde(conteo)) if conteo.abierto else 0, "miga": conteo.folio,
        "siguiente": fichas.siguiente_conteo(abierto=conteo.abierto, puede_editar=permisos_de(request)["editar"],
                                             contadas=conteo.n_contadas, partidas=conteo.n_partidas),
        **fichas.ficha_conteo(conteo, registros=historial(conteo).select_related("usuario", "content_type")),
    })  # fmt: skip


@require_POST
@requiere("inventario.editar")
def conteo_capturar(request, pk):
    conteo = _conteo(request, pk)
    destino = reverse("almacen:conteo", args=[conteo.pk])
    form = CapturaForm(request.POST)
    if not form.is_valid():
        return responder(request, destino, errores_de(form), ok=False)
    clave = " ".join(form.cleaned_data["clave"].split())
    partida = conteo.partidas.select_related("producto").filter(producto__codigo__iexact=clave).first()
    if partida is None:
        return responder(request, destino, f"La clave «{clave}» no está en este conteo.", ok=False)
    try:
        inventario.capturar_conteo(conteo, {partida.pk: form.cleaned_data["contado"]}, request.user)
    except ValidationError as error:
        return responder(request, destino, mensaje_de(error), ok=False)
    return responder(request, destino, f"{partida.producto.codigo}: {form.cleaned_data['contado'].normalize():f} contados.")


@require_POST
@requiere("inventario.editar")
def conteo_quitar(request, pk, partida_pk):
    conteo = _conteo(request, pk)
    partida = get_object_or_404(conteo.partidas.select_related("producto"), pk=partida_pk)
    destino = reverse("almacen:conteo", args=[conteo.pk])
    try:
        inventario.capturar_conteo(conteo, {partida.pk: None}, request.user)
    except ValidationError as error:
        return responder(request, destino, mensaje_de(error), ok=False)
    return responder(request, destino, f"Se quitó el conteo de {partida.producto.codigo}.")


@require_POST
@requiere("inventario.editar")
def conteo_aplicar(request, pk):
    conteo = _conteo(request, pk)
    destino = reverse("almacen:conteo", args=[conteo.pk])
    try:
        movimientos = servicios.aplicar_conteo(conteo, request.user)
    except ValidationError as error:
        return responder(request, destino, mensaje_de(error), ok=False)
    n = len(movimientos)
    return responder(request, destino, f"Conteo cerrado. Se generaron {n} ajuste{'s' if n != 1 else ''}.")


@require_POST
@requiere("inventario.editar")
def conteo_cancelar(request, pk):
    conteo = _conteo(request, pk)
    destino = reverse("almacen:conteo", args=[conteo.pk])
    form = CancelarConteoForm(request.POST)
    if not form.is_valid():
        return responder(request, destino, errores_de(form), ok=False)
    try:
        inventario.cancelar_conteo(conteo, request.user, form.cleaned_data["motivo"])
    except ValidationError as error:
        return responder(request, destino, mensaje_de(error), ok=False)
    return responder(request, destino, f"Conteo {conteo.folio} cancelado; las existencias no cambiaron.")
