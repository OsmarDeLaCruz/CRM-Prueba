"""Alertas de cotización duplicada (comercial.duplicadas): el listado de las que faltan por revisar y la decisión.

Solo Dirección y Administración; para cualquier otro rol la pantalla no existe (403), así el vendedor no sabe que se
avisó ni de quién es la otra cotización.
"""

from django.core.exceptions import PermissionDenied, ValidationError
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.views.decorators.http import require_POST, require_safe
from djangom.permisos import requiere
from djangom.web.vistas import responder

from nucleo.empresa import de_mis_empresas

from . import duplicadas
from .models import AlertaDuplicada, EstadoAlertaDuplicada, EstadoCotizacion

RECIENTES = 30


def _revisor(request) -> None:
    if not duplicadas.puede_revisar(request.user):
        raise PermissionDenied


@require_safe
@requiere("cotizaciones.ver")
def listado(request):
    _revisor(request)
    base = AlertaDuplicada.objects.select_related("cotizacion__venta__cliente", "cotizacion__venta__vendedor",
                                                  "parecida__venta__vendedor", "resuelta_por")  # fmt: skip
    base = de_mis_empresas(base, request.user, "cotizacion__razon_social")
    resueltas = base.exclude(estado=EstadoAlertaDuplicada.PENDIENTE)[:RECIENTES]
    pendientes = base.filter(pk__in=duplicadas.pendientes(request.user).values("pk"))
    return render(request, "comercial/cotizaciones/duplicadas.html", {
        "pendientes": duplicadas.marcar_visibles(pendientes, request.user),
        "resueltas": duplicadas.marcar_visibles(resueltas, request.user),
    })  # fmt: skip


@require_POST
@requiere("cotizaciones.editar")
def resolver(request, pk):
    _revisor(request)
    alerta = get_object_or_404(de_mis_empresas(AlertaDuplicada.objects.all(), request.user, "cotizacion__razon_social"),
                               pk=pk)  # fmt: skip
    destino = reverse("comercial:alertas_duplicadas")
    try:
        alerta = duplicadas.resolver(alerta, request.user, request.POST.get("decision", ""))
    except ValidationError as error:
        return responder(request, destino, " ".join(error.messages), ok=False)
    cot = alerta.cotizacion
    if alerta.estado == EstadoAlertaDuplicada.NUEVA:
        mensaje = "La cotización sigue su curso como nueva."
    elif cot.estado == EstadoCotizacion.CANCELADA:
        mensaje = "La cotización quedó cancelada como duplicada."
    else:
        mensaje = f"Quedó marcada como duplicada; no se canceló porque ya está {cot.get_estado_display().lower()}."
    return responder(request, destino, mensaje)
