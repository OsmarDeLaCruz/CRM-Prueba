"""Apartados: material comprometido para clientes, por estado y etapa de preparación; avanzar etapa, entregar y liberar
con motivo. Entregar aquí es solo material interno de una OT; lo de un cliente lleva a su remisión, donde queda la
firma. Escrituras por almacen.servicios; filtrados por la empresa activa."""

from urllib.parse import urlencode

from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST
from djangom.permisos import requiere
from djangom.texto import buscar
from djangom.web.vistas import errores_de, paginar, responder

from nucleo.empresa import filtrar_por_empresa
from nucleo.roles import puede_accion

from . import servicios
from .forms_inventario import FiltroApartados, LiberarForm
from .models import Apartado, EstadoApartado, Origen
from .vistas_comun import DIAS_MAXIMOS_PRESTAMO, mensaje_de, permisos_de, sin_pagina, url


def _base(request):
    qs = Apartado.objects.select_related("producto", "almacen", "razon_social", "cliente", "cotizacion", "orden_trabajo",
                                         "remision", "creado_por")  # fmt: skip
    return filtrar_por_empresa(qs, request)


def _remision_de(apartado: Apartado) -> str:
    """A dónde va la salida de lo que es para un cliente; vacío si es material interno de una OT."""
    if apartado.origen == Origen.REMISION:
        return url("operacion:remision_detalle", apartado.remision_id)
    if apartado.origen == Origen.COTIZACION:
        return f"{url('operacion:remision_nueva')}?cotizacion={apartado.cotizacion_id}"
    return ""


def _anotar(apartados, hoy) -> None:
    for a in apartados:
        a.remision_url = _remision_de(a)
        a.en_otra_empresa = a.activo and a.almacen_id != a.razon_social.almacen_id
        a.dias = (hoy - timezone.localdate(a.creado)).days
        a.vencido_fecha = a.activo and a.fecha_limite is not None and a.fecha_limite < hoy
        a.antiguo = a.activo and a.dias > DIAS_MAXIMOS_PRESTAMO
        a.origen_url = {"cotizacion_aceptada": url("comercial:cotizacion_detalle", a.cotizacion_id) if a.cotizacion_id else "",
                        "remision": url("operacion:remision_detalle", a.remision_id) if a.remision_id else "",
                        "orden_trabajo": url("operacion:ot_detalle", a.orden_trabajo_id) if a.orden_trabajo_id else "",
                        }.get(a.origen, "")  # fmt: skip
        if a.en_otra_empresa:
            a.estado_texto, a.tono = f"Apartado en {a.almacen}", "error"
        elif a.estado == EstadoApartado.ACTIVO:
            a.estado_texto, a.tono = a.get_etapa_display(), "aviso"
        else:
            a.estado_texto = "Entregado" if a.entregado_en else a.get_estado_display()
            a.tono = {"consumido": "bien", "vencido": "error"}.get(a.estado, "neutro")


def filtrar(request, consulta):
    """(filtro, datos, estado, consulta) de la lista; sin estado en la consulta, solo los activos."""
    filtro = FiltroApartados(consulta or None)
    datos = filtro.cleaned_data if filtro.is_valid() else {}
    estado = datos.get("estado") or "activo"
    qs = _base(request)
    if estado != "todos":
        qs = qs.filter(estado=estado)
    if datos.get("etapa"):
        qs = qs.filter(etapa=datos["etapa"], estado=EstadoApartado.ACTIVO)
    qs = buscar(qs, datos.get("q", ""), ["producto__codigo", "producto__nombre", "cliente__nombre",
                                         "orden_trabajo__folio", "remision__folio", "cotizacion__folio"])
    return filtro, datos, estado, qs


def contar(request, consulta) -> int:
    """Número de una pestaña de vistas: mismo alcance que la lista (empresa activa y filtros)."""
    return filtrar(request, consulta)[3].count()


@requiere("inventario.ver")
def apartados(request):
    filtro, datos, estado, qs = filtrar(request, request.GET)
    pagina = paginar(request, qs.order_by("-creado", "-pk"), 25)
    _anotar(pagina, timezone.localdate())
    return render(request, "almacen/apartados/lista.html", {
        "filtro": filtro, "estado": estado, "pagina": pagina, "puede": permisos_de(request),
        "query": urlencode(sin_pagina(request)), "dias_maximos": DIAS_MAXIMOS_PRESTAMO,
        "hay_filtros": bool(datos.get("q") or datos.get("etapa")) or estado != "activo",
        "puede_remisionar": puede_accion(request.user, "remisiones", "crear"),
    })  # fmt: skip


def _apartado(request, pk) -> Apartado:
    return get_object_or_404(_base(request), pk=pk)


def _accion(request, pk, hacer, exito: str):
    apartado = _apartado(request, pk)
    destino = reverse("almacen:apartados")
    try:
        hacer(apartado)
    except ValidationError as error:
        return responder(request, destino, mensaje_de(error), ok=False)
    return responder(request, destino, exito.format(a=apartado))


@require_POST
@requiere("inventario.editar")
def apartado_avanzar(request, pk):
    return _accion(request, pk, lambda a: servicios.avanzar_etapa(a, request.user), "Apartado de {a.producto.codigo} avanzado.")


@require_POST
@requiere("inventario.editar")
def apartado_entregar(request, pk):
    apartado = _apartado(request, pk)
    if apartado.origen == Origen.COTIZACION and not puede_accion(request.user, "remisiones", "crear"):
        return responder(request, reverse("almacen:apartados"), "Esto va a un cliente: pide su remisión a Ventas.", ok=False)
    destino = _remision_de(apartado) or reverse("almacen:apartados")
    try:
        servicios.entregar_interno(apartado, request.user)
    except ValidationError as error:
        return responder(request, destino, mensaje_de(error), ok=False)
    return responder(request, destino, f"Se entregó lo apartado de {apartado.producto.codigo}.")


@requiere("inventario.editar")
def apartado_liberar(request, pk):
    apartado = _apartado(request, pk)
    plantilla = "almacen/apartados/liberar.html"
    form = LiberarForm(request.POST or None)
    if request.method == "POST" and form.is_valid():
        try:
            servicios.liberar(apartado, request.user, form.cleaned_data["motivo"])
        except ValidationError as error:
            form.add_error(None, error)
        else:
            return responder(request, reverse("almacen:apartados"), f"Apartado de {apartado.producto.codigo} liberado.")
    if request.method == "POST":
        return responder(request, reverse("almacen:apartados"), errores_de(form), ok=False, form=form,
                         plantilla=plantilla, contexto={"apartado": apartado})  # fmt: skip
    return render(request, plantilla, {"form": form, "apartado": apartado})
