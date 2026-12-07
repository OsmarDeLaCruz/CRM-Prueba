"""Solicitudes de producto: se piden desde la cotización (nombre y descripción, uso inmediato), Dirección las aprueba o las
elimina en Configuración, y Almacén completa la clave, el precio y los demás datos de las aprobadas."""

from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.views.decorators.http import require_POST
from djangom import permisos
from djangom.permisos import requiere
from djangom.web.vistas import responder

from nucleo.roles import bandera, puede_accion

from . import servicios
from .models import EstadoSolicitudProducto, SolicitudProducto

ESTADOS = {"pendiente": "Por revisar", "aprobada": "Aprobadas", "eliminada": "Eliminadas", "todas": "Todas"}


def puede_pedir(usuario) -> bool:
    """Quien cotiza puede pedir un producto nuevo para su partida."""
    return puede_accion(usuario, "cotizaciones", "crear") or puede_accion(usuario, "cotizaciones", "editar")


@require_POST
@requiere("cotizaciones.editar")
def solicitar(request):
    """Alta inmediata desde la cotización: responde con lo que el renglón necesita para usar el producto ya."""
    if not puede_pedir(request.user):
        return permisos.sin_permiso(request, modulo="cotizaciones")
    try:
        solicitud = servicios.solicitar_producto(
            request.user, nombre=request.POST.get("nombre", ""), descripcion=request.POST.get("descripcion", ""),
            cotizacion=None)  # fmt: skip
    except ValidationError as error:
        return responder(request, reverse("comercial:cotizaciones"), "; ".join(error.messages), ok=False)
    producto = solicitud.producto
    datos = {"id": producto.pk, "codigo": producto.codigo, "nombre": producto.nombre,
             "descripcion": solicitud.descripcion, "texto": f"{producto.codigo} · {producto.nombre}"}  # fmt: skip
    return responder(request, reverse("comercial:cotizaciones"),
                     f"Se creó «{producto.nombre}» ({producto.codigo}); Dirección lo revisará.", datos=datos)


@requiere("configuracion.ver")
def listado(request):
    estado = request.GET.get("estado") if request.GET.get("estado") in ESTADOS else "pendiente"
    qs = SolicitudProducto.objects.select_related("producto", "solicitado_por", "resuelta_por")
    if estado != "todas":
        qs = qs.filter(estado=estado)
    cuentas = {e: SolicitudProducto.objects.filter(estado=e).count() for e in EstadoSolicitudProducto.values}
    filas = [(s, reverse("catalogos:producto_detalle", args=[s.producto_id]) if s.producto_id else "") for s in qs[:200]]
    return render(request, "catalogos/solicitudes/listado.html", {
        "filas": filas, "estado": estado, "estados": ESTADOS, "cuentas": cuentas,
        "puede_resolver": bandera(request.user, "es_direccion"),
        "puede_completar": puede_accion(request.user, "productos", "editar")})  # fmt: skip


def _resolver(request, pk, accion):
    if not bandera(request.user, "es_direccion"):
        return permisos.sin_permiso(request, modulo="configuracion")
    solicitud = get_object_or_404(SolicitudProducto, pk=pk)
    destino = reverse("configuracion:solicitudes_producto")
    try:
        accion(solicitud)
    except ValidationError as error:
        return responder(request, destino, "; ".join(error.messages), ok=False)
    return None


@require_POST
@requiere("configuracion.editar")
def aprobar(request, pk):
    negado = _resolver(request, pk, lambda s: servicios.aprobar_solicitud(s, request.user))
    return negado or responder(request, reverse("configuracion:solicitudes_producto"),
                               "Solicitud aprobada: se avisó a Almacén para completar clave, precio y datos.")


@require_POST
@requiere("configuracion.editar")
def eliminar(request, pk):
    motivo = request.POST.get("motivo", "")
    negado = _resolver(request, pk, lambda s: servicios.eliminar_solicitud(s, request.user, motivo))
    return negado or responder(request, reverse("configuracion:solicitudes_producto"), "Solicitud eliminada.")
