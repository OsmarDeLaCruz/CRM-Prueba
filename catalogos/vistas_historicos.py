"""Consulta de los históricos importados (cotizaciones de Exa y OT de Access): una lista con búsqueda, la pestaña
«Históricos» de la ficha del cliente y la paleta usan los mismos `*_visibles`.

Cotizaciones: piden «cotizaciones.ver», se limitan a la empresa activa y, con «solo lo propio», a las del vendedor o
a las de sus clientes (el vendedor histórico muchas veces no se pudo ligar a una cuenta). OT: piden
«ordenes_trabajo.ver»; no traen razón social en el original.
"""

from django.db.models import Q
from django.shortcuts import render
from djangom import permisos
from djangom.texto import buscar
from djangom.ui.pestanas import elegir

from nucleo.empresa import filtrar_por_empresa
from nucleo.roles import solo_lo_propio

from .models import CotizacionHistorica, OrdenTrabajoHistorica

TOPE = 300


def _solo_propias(usuario, modulo: str) -> bool:
    rol = permisos.rol_de(usuario)
    return bool(rol) and not usuario.is_superuser and any(solo_lo_propio(r.clave, modulo) for r in rol.partes)


def cotizaciones_visibles(request):
    if not permisos.puede(request.user, "cotizaciones.ver"):
        return None
    qs = filtrar_por_empresa(CotizacionHistorica.objects.select_related("cliente", "razon_social"), request)
    if _solo_propias(request.user, "cotizaciones"):
        qs = qs.filter(Q(vendedor=request.user) | Q(cliente__responsable=request.user))
    return qs


def ordenes_visibles(request):
    if not permisos.puede(request.user, "ordenes_trabajo.ver"):
        return None
    return OrdenTrabajoHistorica.objects.select_related("cliente")


def lista(request):
    cotizaciones, ordenes = cotizaciones_visibles(request), ordenes_visibles(request)
    opciones = [o for o, qs in ((("cotizaciones", "Cotizaciones"), cotizaciones), (("ot", "Órdenes de trabajo"), ordenes))
                if qs is not None]  # fmt: skip
    if not opciones:
        return permisos.sin_permiso(request, modulo="cotizaciones")
    actual, pestanas = elegir(request, opciones)
    q = (request.GET.get("q") or "").strip()[:120]
    if actual == "cotizaciones":
        filas = buscar(cotizaciones, q, ["folio", "cliente_texto", "cliente__nombre", "vendedor_texto"])
    else:
        filas = buscar(ordenes, q, ["folio", "cliente_texto", "cliente__nombre", "bomba", "motor", "sello", "numero_serie"])
    filas = list(filas.order_by("-fecha", "-pk")[:TOPE])
    return render(request, "catalogos/historicos.html", {"actual": actual, "pestanas": pestanas, "q": q,
                                                         "filas": filas, "tope": TOPE})  # fmt: skip
