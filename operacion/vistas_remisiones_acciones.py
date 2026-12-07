"""Acciones del detalle de una remisión: confirmar salida, devolver (parcial por partida), facturar, cancelar con
motivo y firma de recibido. Todas por servicios de operación; los permisos, como en vistas_remisiones."""

from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.views.decorators.http import require_POST
from djangom.permisos import requiere
from djangom.web.vistas import responder

from nucleo.alcance import remisiones_visibles
from nucleo.roles import puede_accion

from . import servicios, servicios_equipos
from .forms_remisiones import FacturaForm, RecibidoForm
from .models import Remision
from .vistas_comun import mensaje_de
from .vistas_remisiones import _detalle


def _remision(request, pk, modulo="remisiones", accion="editar"):
    remision = get_object_or_404(remisiones_visibles(request.user, Remision.objects.all()), pk=pk)
    if not puede_accion(request.user, modulo, accion):
        raise Http404
    return remision


def _hacer(request, remision, funcion, ok: str, ancla=None):
    try:
        funcion()
    except ValidationError as error:
        return responder(request, _detalle(remision, ancla), mensaje_de(error), ok=False)
    return responder(request, _detalle(remision, ancla), ok)


@require_POST
@requiere("remisiones.ver")
def remision_salida(request, pk):
    remision = _remision(request, pk, "inventario")
    return _hacer(request, remision, lambda: servicios.confirmar_salida(remision, request.user),
                  "Se confirmó la salida de almacén.")  # fmt: skip


@require_POST
@requiere("remisiones.editar")
def remision_facturar(request, pk):
    remision = _remision(request, pk)
    form = FacturaForm(request.POST)
    factura = form.cleaned_data["factura"] if form.is_valid() else ""
    return _hacer(request, remision, lambda: servicios.facturar_remision(remision, request.user, factura),
                  f"La remisión {remision.folio} quedó facturada.")  # fmt: skip


@require_POST
@requiere("remisiones.editar")
def remision_cancelar(request, pk):
    remision = _remision(request, pk)
    motivo = request.POST.get("motivo", "")
    return _hacer(request, remision, lambda: servicios.cancelar_remision(remision, request.user, motivo),
                  f"La remisión {remision.folio} quedó cancelada.")  # fmt: skip


@require_POST
@requiere("remisiones.editar")
def remision_devolver(request, pk):
    remision = _remision(request, pk)
    devoluciones = {}
    try:
        for partida in remision.partidas.all():
            texto = (request.POST.get(f"devuelve_{partida.pk}") or "").strip()
            if texto:
                devoluciones[partida.pk] = Decimal(texto)
    except InvalidOperation:
        return responder(request, _detalle(remision), "Escribe las cantidades con números.", ok=False)
    return _hacer(request, remision, lambda: servicios.devolver_remision(remision, request.user, devoluciones),
                  "Se registró la devolución.")  # fmt: skip


@require_POST
@requiere("remisiones.ver")
def remision_recibido(request, pk):
    remision = _remision(request, pk, accion="crear")
    form = RecibidoForm(request.POST)
    if not form.is_valid():
        errores = [e for lista in form.errors.values() for e in lista]
        return responder(request, _detalle(remision, "firma"), " ".join(errores), ok=False, form=form)
    return _hacer(request, remision, lambda: servicios_equipos.firmar_remision(
        remision, request.user, nombre=form.cleaned_data["recibido_por"], png=form.cleaned_data["firma"] or None),
        "Se guardó la recepción.", "firma")  # fmt: skip


@require_POST
@requiere("remisiones.ver")
def remision_firma_borrar(request, pk):
    remision = _remision(request, pk, accion="crear")
    return _hacer(request, remision, lambda: servicios_equipos.borrar_firma_remision(remision, request.user),
                  "Se quitó la firma.", "firma")  # fmt: skip
