"""Pantallas del conteo físico: la lista, abrir uno, capturar lo contado como en una hoja (Enter baja a la siguiente
fila), ver las diferencias y aplicarlas o cancelar el conteo. Las escrituras van por `acciones.ejecutar`, como en
`vistas`."""

from urllib.parse import urlencode

from django.db.models import Count, F, Q
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from djangom import acciones
from djangom.auditoria import historial
from djangom.conf import ajuste
from djangom.permisos.vistas import requiere, revisar
from djangom.texto import buscar
from djangom.web.vistas import errores_de, id_entero, paginar, responder

from . import servicios
from .apps import MODULO
from .forms import ConteoNuevoForm
from .models import Conteo
from .vistas import puede, rechazo, sin_pagina

VISTAS = [("", "Todas"), ("sin_contar", "Sin contar"), ("contadas", "Contadas"), ("diferencias", "Con diferencia")]
PREFIJO = "contado-"


def _conteos():
    contadas = Q(partidas__contado__isnull=False)
    return Conteo.objects.select_related("almacen").annotate(
        n_partidas=Count("partidas"),
        n_contadas=Count("partidas", filter=contadas),
        n_diferencias=Count("partidas", filter=contadas & ~Q(partidas__contado=F("partidas__sistema"))),
    )


@requiere(f"{MODULO}.ver")
def conteos(request):
    plantilla = "djangom/inventario/conteos.html"
    pagina = paginar(request, _conteos().order_by("-creado", "-pk"), 30)
    contexto = {"pagina": pagina, "query": "", "puede": puede(request)}
    if request.method != "POST":
        return render(request, plantilla, {"form": ConteoNuevoForm(), **contexto})
    if (respuesta := revisar(request, f"{MODULO}.editar")) is not None:
        return respuesta
    form = ConteoNuevoForm(request.POST)
    if form.is_valid():
        d = form.cleaned_data
        datos = {"almacen": d["almacen"].pk, "categoria": d["categoria"].pk if d["categoria"] else None,
                 "notas": d["notas"]}  # fmt: skip
        try:
            conteo = acciones.ejecutar("inventario.crear_conteo", request.user, datos).valor
        except acciones.ReglaDeNegocio as error:
            form.add_error(None, rechazo(error))
        else:
            url = reverse("djangom_inventario:conteo", args=[conteo.pk])
            return responder(request, url, f"Conteo {conteo.folio} abierto con {conteo.partidas.count()} productos.")
    url = reverse("djangom_inventario:conteos")
    return responder(request, url, errores_de(form), ok=False, form=form, plantilla=plantilla, contexto=contexto)


def _partidas(conteo, vista: str, q: str):
    qs = conteo.partidas.select_related("producto")
    if vista == "sin_contar":
        qs = qs.filter(contado__isnull=True)
    elif vista == "contadas":
        qs = qs.filter(contado__isnull=False)
    elif vista == "diferencias":
        qs = qs.filter(contado__isnull=False).exclude(contado=F("sistema"))
    return buscar(qs, q, ["producto__busqueda"]).order_by("producto__codigo")


@requiere(f"{MODULO}.ver")
def conteo(request, pk):
    conteo = get_object_or_404(_conteos(), pk=pk)
    url = request.get_full_path()
    if request.method == "POST":
        if (respuesta := revisar(request, f"{MODULO}.editar")) is not None:
            return respuesta
        contados = {}
        for nombre, valor in request.POST.items():
            if nombre.startswith(PREFIJO) and (partida := id_entero(nombre[len(PREFIJO) :])) is not None:
                contados[partida] = valor.strip()
        try:
            datos = {"id": conteo.pk, "contados": contados}
            cambiaron = acciones.ejecutar("inventario.capturar_conteo", request.user, datos).valor["cambiaron"]
        except acciones.ReglaDeNegocio as error:
            return responder(request, url, " ".join(rechazo(error).messages), ok=False)
        mensaje = f"Se guardaron {cambiaron} partida{'s' if cambiaron != 1 else ''}." if cambiaron else "Sin cambios."
        return responder(request, url, mensaje)
    vista = request.GET.get("ver", "") if request.GET.get("ver", "") in dict(VISTAS) else ""
    q = (request.GET.get("q") or "").strip()[:120]
    pagina = paginar(request, _partidas(conteo, vista, q), int(ajuste("INVENTARIO_POR_PAGINA", 50)))
    movidos = servicios.movidos_desde(conteo) if conteo.abierto else set()
    for p in pagina:
        p.movido = p.producto_id in movidos
    return render(request, "djangom/inventario/conteo.html", {
        "conteo": conteo, "pagina": pagina, "vistas": VISTAS, "vista": vista, "q": q, "prefijo": PREFIJO,
        "query": urlencode(sin_pagina(request)), "puede": puede(request), "hay_movidos": bool(movidos),
        "registros": historial(conteo).select_related("usuario", "content_type"),
    })  # fmt: skip


@require_POST
@requiere(f"{MODULO}.administrar")
def conteo_aplicar(request, pk):
    conteo = get_object_or_404(Conteo, pk=pk)
    url = reverse("djangom_inventario:conteo", args=[conteo.pk])
    try:
        movimientos = acciones.ejecutar("inventario.aplicar_conteo", request.user, {"id": conteo.pk}).valor["ajustes"]
    except acciones.ReglaDeNegocio as error:
        return responder(request, url, " ".join(rechazo(error).messages), ok=False)
    n = len(movimientos)
    return responder(request, url, f"Conteo {conteo.folio} aplicado: {n} ajuste{'s' if n != 1 else ''}.")


@require_POST
@requiere(f"{MODULO}.administrar")
def conteo_cancelar(request, pk):
    conteo = get_object_or_404(Conteo, pk=pk)
    url = reverse("djangom_inventario:conteo", args=[conteo.pk])
    datos = {"id": conteo.pk, "motivo": request.POST.get("motivo", "")[:200]}
    try:
        acciones.ejecutar("inventario.cancelar_conteo", request.user, datos)
    except acciones.ReglaDeNegocio as error:
        return responder(request, url, " ".join(rechazo(error).messages), ok=False)
    return responder(request, url, f"Conteo {conteo.folio} cancelado: las existencias no cambiaron.")
