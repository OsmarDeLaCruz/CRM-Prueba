"""Acciones sobre una cotización: cambio de estado (solo transiciones válidas), aceptar y convertir, nueva versión y
copia. Todas por POST, con «cotizaciones.crear» (puedeCotizar) y la cotización visible para el usuario; escriben
solo por comercial.servicios."""

from django.core.exceptions import ValidationError
from django.shortcuts import render
from django.urls import reverse
from django.views.decorators.http import require_http_methods, require_POST
from djangom.permisos import requiere
from djangom.web.vistas import responder

from nucleo.roles import puede_accion

from . import servicios
from .forms_cotizaciones import ConvertirForm, EstadoForm
from .models import EstadoCotizacion
from .vistas_cotizaciones import obtener, partidas_de, puede_cotizar, url_detalle, url_o_vacio

E = EstadoCotizacion


def _sin_permiso(request, cot):
    return responder(request, url_detalle(cot), "Tu rol no puede cambiar cotizaciones.", ok=False)


def _mensaje(error: ValidationError) -> str:
    return " ".join(error.messages)


@require_POST
@requiere("cotizaciones.editar")
def estado(request, pk):
    cot = obtener(request, pk)
    if not puede_cotizar(request.user):
        return _sin_permiso(request, cot)
    form = EstadoForm(request.POST)
    if not form.is_valid():
        primero = next(iter(form.errors.values()))[0]
        return responder(request, url_detalle(cot), primero, ok=False, form=form)
    d = form.cleaned_data
    try:
        cot = servicios.cambiar_estado(cot, request.user, d["destino"], motivo=d.get("motivo", ""),
                                       competidor=d.get("competidor", ""))  # fmt: skip
    except ValidationError as error:
        return responder(request, url_detalle(cot), _mensaje(error), ok=False)
    return responder(request, url_detalle(cot), f"La cotización {cot.folio} quedó {cot.get_estado_display().lower()}.",
                     datos={"estado": cot.estado})  # fmt: skip


def _resumen(resultado: dict) -> str:
    partes = []
    if resultado["remision"]:
        partes.append(f"remisión {resultado['remision'].folio}")
    for ot in resultado["ordenes_trabajo"]:
        partes.append(f"OT {ot.folio}")
    if n := len(resultado["apartados"]):
        partes.append(f"{n} apartado{'s' if n != 1 else ''}")
    for s in resultado["solicitudes_compra"]:
        partes.append(f"solicitud de compra {s.folio}")
    return ", ".join(partes) if partes else "sin documentos (solo servicios)"


@require_http_methods(["GET", "POST"])
@requiere("cotizaciones.ver", editar="cotizaciones.editar")
def convertir(request, pk):
    """Aceptar con la OC del cliente y decidir qué pasa con cada partida. En el detalle va como diálogo; esta página
    sirve sin JS y para volver con los errores."""
    from almacen import servicios as almacen

    cot = obtener(request, pk)
    if not puede_cotizar(request.user):
        return _sin_permiso(request, cot)
    partidas = partidas_de(cot)
    for p in partidas:
        p.sugerida = servicios.accion_sugerida(p, cot.razon_social)
        p.disponible = almacen.disponible(p.producto, cot.razon_social) if p.producto_id else None
    form = ConvertirForm(request.POST or None, partidas=partidas, initial={"oc_cliente": cot.oc_cliente})
    if request.method == "POST" and form.is_valid():
        try:
            resultado = servicios.convertir(cot, request.user, oc_cliente=form.cleaned_data["oc_cliente"],
                                            acciones=form.acciones())  # fmt: skip
        except ValidationError as error:
            if hasattr(error, "error_dict") and "oc_cliente" in error.error_dict:
                form.add_error("oc_cliente", error.error_dict["oc_cliente"])
            else:
                form.add_error(None, _mensaje(error))
        else:
            destino = url_detalle(cot)
            if resultado["remision"] and (url := url_o_vacio("operacion:remision_detalle", resultado["remision"].pk)):
                destino = url
            return responder(request, destino, f"Cotización {cot.folio} aceptada: {_resumen(resultado)}.")
    status = 422 if request.method == "POST" else 200
    return render(request, "comercial/cotizaciones/convertir.html", {"cot": cot, "form": form}, status=status)


@require_POST
@requiere("cotizaciones.editar")
def nueva_version(request, pk):
    cot = obtener(request, pk)
    if not puede_cotizar(request.user):
        return _sin_permiso(request, cot)
    try:
        nueva = servicios.nueva_version(cot, request.user, confirmar=True)
    except ValidationError as error:
        return responder(request, url_detalle(cot), _mensaje(error), ok=False)
    destino = reverse("comercial:cotizacion_editar", args=[nueva.pk])
    return responder(request, destino, f"Se creó la versión {nueva.folio}; {cot.folio} quedó reemplazada.",
                     datos={"id": nueva.pk, "url": destino})  # fmt: skip


@require_POST
@requiere("cotizaciones.editar")
def pedir_levantamiento(request, pk):
    """«Pedir el levantamiento al cliente»: crea (o retoma) el levantamiento de la cotización y su enlace de 30 días, y
    lleva al detalle del levantamiento, donde está el enlace para copiar y mandar al cliente."""
    cot = obtener(request, pk)
    if not puede_cotizar(request.user) or not puede_accion(request.user, "levantamientos", "crear"):
        return _sin_permiso(request, cot)
    try:
        lev, creado = servicios.levantamiento_remoto(cot, request.user)
    except ValidationError as error:
        return responder(request, url_detalle(cot), _mensaje(error), ok=False)
    destino = reverse("comercial:levantamiento_detalle", args=[lev.pk]) + "#enlace"
    texto = (f"Se creó el levantamiento {lev.folio} y su enlace de 30 días: cópialo y mándaselo al cliente."
             if creado else f"Enlace del levantamiento {lev.folio}: cópialo y mándaselo al cliente.")
    return responder(request, destino, texto, datos={"id": lev.pk, "url": destino})


@require_POST
@requiere("cotizaciones.editar")
def duplicar(request, pk):
    cot = obtener(request, pk)
    if not puede_cotizar(request.user):
        return _sin_permiso(request, cot)
    try:
        copia = servicios.duplicar_cotizacion(cot, request.user)
    except ValidationError as error:
        return responder(request, url_detalle(cot), _mensaje(error), ok=False)
    destino = reverse("comercial:cotizacion_editar", args=[copia.pk])
    return responder(request, destino, f"Se copió {cot.folio} en la cotización {copia.folio}.",
                     datos={"id": copia.pk, "url": destino})  # fmt: skip
