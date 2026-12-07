"""Inicio (tablero operativo por rol), página de búsqueda (/buscar/, con las fuentes de la paleta) y aviso de pendientes.

Cada cifra sale solo si el rol ve su módulo, respeta la empresa activa y «solo lo propio» de Ventas, y enlaza a su
listado filtrado. Los modelos de cada área se importan dentro de las funciones (nucleo es la raíz de las dependencias).
"""

from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal

from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.urls import NoReverseMatch, reverse
from django.utils import timezone
from djangom import paleta, permisos
from djangom.formato import dinero
from djangom.web.vistas import quiere_json

from .empresa import empresa_activa, filtrar_por_empresa
from .marco import menu
from .roles import bandera, es_interno, puede_accion

ACTIVAS_OT = ["abierta", "en_proceso", "esperando_material"]


@dataclass
class Cifra:
    titulo: str
    valor: str
    url: str = ""
    nota: str = ""
    alerta: bool = False


def _url(nombre: str, *args, **consulta) -> str:
    try:
        base = reverse(nombre, args=args)
    except NoReverseMatch:
        return ""
    if consulta:
        from urllib.parse import urlencode

        base = f"{base}?{urlencode(consulta)}"
    return base


def _propias(usuario, modulo):
    from finanzas.comun import solo_propias

    return solo_propias(usuario, modulo)


def _puede(usuario, modulo):
    return permisos.puede(usuario, modulo, "ver")


def _cotizaciones(request):
    from comercial.models import Cotizacion, sin_autoguardadas_ajenas

    qs = sin_autoguardadas_ajenas(filtrar_por_empresa(Cotizacion.objects.all(), request), request.user)
    if _propias(request.user, "cotizaciones"):
        qs = qs.filter(venta__vendedor=request.user)
    return qs


def _oportunidades_vencidas(request, solo_mias=False):
    from comercial.models import FichaOportunidad

    qs = FichaOportunidad.objects.filter(oportunidad__etapa__tipo="abierta",
                                         fecha_proxima_accion__lt=timezone.localdate())  # fmt: skip
    qs = filtrar_por_empresa(qs, request)
    if solo_mias or _propias(request.user, "crm"):
        qs = qs.filter(oportunidad__responsable=request.user)
    return qs


def cifras(request) -> list[Cifra]:
    """El tablero del usuario: lo que pide acción primero, luego el pulso del mes."""
    from almacen.models import Apartado
    from operacion.models import OrdenTrabajo, Remision

    u, hoy = request.user, timezone.localdate()
    lista = []
    if _puede(u, "cotizaciones"):
        n = _cotizaciones(request).filter(estado__in=["enviada", "en_seguimiento"],
                                          venta__vigencia__range=(hoy, hoy + timedelta(days=7))).count()  # fmt: skip
        lista.append(Cifra("Cotizaciones por vencer", str(n), _url("comercial:cotizaciones", vence="7"),
                           "Vencen en los próximos 7 días", n > 0))  # fmt: skip
    if _puede(u, "crm"):
        n = _oportunidades_vencidas(request).count()
        lista.append(Cifra("Acciones de CRM vencidas", str(n), _url("comercial:crm", vencidas="1"),
                           "Próxima acción con fecha pasada", n > 0))  # fmt: skip
    if _puede(u, "ordenes_trabajo"):
        from nucleo.alcance import ots_visibles

        ots = ots_visibles(u, filtrar_por_empresa(OrdenTrabajo.objects.all(), request))
        atrasadas = ots.filter(estado__in=ACTIVAS_OT, fecha_compromiso__lt=hoy).count()
        esperando = ots.filter(estado="esperando_material").count()
        lista.append(Cifra("OT atrasadas", str(atrasadas), _url("operacion:ordenes_trabajo", atrasadas="1"),
                           "Activas con la fecha compromiso pasada", atrasadas > 0))  # fmt: skip
        lista.append(Cifra("OT esperando material", str(esperando),
                           _url("operacion:ordenes_trabajo", estado="esperando_material")))  # fmt: skip
    if _puede(u, "inventario"):
        n = filtrar_por_empresa(Apartado.objects.filter(estado__in=["activo", "vencido"]), request).filter(
            fecha_limite__lt=hoy).count()  # fmt: skip
        lista.append(Cifra("Apartados vencidos", str(n), _url("reportes:reporte", "vencidos"),
                           "Activos con la fecha límite pasada", n > 0))  # fmt: skip
    if bandera(u, "autorizar_compra"):
        from abasto.models import SolicitudCompra
        from nucleo.alcance import solicitudes_visibles

        n = filtrar_por_empresa(solicitudes_visibles(u, SolicitudCompra.objects.filter(estado="pendiente")), request).count()
        lista.append(Cifra("Solicitudes de compra por autorizar", str(n), _url("compras:solicitudes", estado="pendiente"),
                           alerta=n > 0))  # fmt: skip
    if _puede(u, "remisiones"):
        from nucleo.alcance import remisiones_visibles

        qs = filtrar_por_empresa(remisiones_visibles(u, Remision.objects.filter(tipo__in=["prestamo", "prueba"],
                                                                                estado__in=["abierta", "vencida"])),
                                 request).filter(fecha_limite_devolucion__lt=hoy)  # fmt: skip
        n = qs.count()
        lista.append(Cifra("Préstamos vencidos", str(n), _url("reportes:reporte", "vencidos"),
                           "Préstamos y pruebas sin devolver", n > 0))  # fmt: skip
    if _puede(u, "costos"):
        from finanzas.models import CostoVenta

        n = filtrar_por_empresa(CostoVenta.objects.filter(cancelada_en__isnull=True), request).exclude(
            estado_revision="confirmado").count()  # fmt: skip
        lista.append(Cifra("Ventas por costear", str(n), _url("finanzas:costos")))
    if _puede(u, "cotizaciones") or _puede(u, "reportes"):
        lista.append(_ventas_del_mes(request, hoy))
    return lista


def _ventas_del_mes(request, hoy) -> Cifra:
    from reportes.base import Filtros, Pesos
    from reportes.consultas_ventas import _ventas

    desde = hoy.replace(day=1)
    f = Filtros(desde, hoy, razon=empresa_activa(request))
    if _propias(request.user, "cotizaciones"):
        f.vendedor = request.user
    pesos = Pesos()
    ventas = _ventas(f, pesos)
    total = sum((v.subtotal for v in ventas), 0)
    nota = f"{len(ventas)} venta{'s' if len(ventas) != 1 else ''} · sin IVA"
    if pesos.sin_tipo:
        nota += f" · {pesos.sin_tipo} sin tipo de cambio"
    url = _url("reportes:reporte", "ventas", mes=f"{hoy:%Y-%m}") if _puede(request.user, "reportes") else ""
    return Cifra("Ventas del mes", dinero(Decimal(total).quantize(Decimal("1")), centavos=False), url, nota)


def inicio(request):
    if not es_interno(request.user):
        if permisos.puede(request.user, "portal.ver"):
            return redirect("portal:inicio")
        return permisos.sin_permiso(request)
    grupos = menu(request.user, "")["grupos"]
    contexto = {"grupos_accesos": grupos, "accesos": [e for _, lista, _ in grupos for e in lista],
                "cifras": cifras(request), "hoy": timezone.localdate()}  # fmt: skip
    return render(request, "nucleo/inicio.html", contexto)


# Página de búsqueda: la de la paleta sin JS, con «Ver todos» hacia la lista de cada fuente.


def _resultados(request, q: str) -> list[tuple[str, str, list[tuple[str, str, str]]]]:
    """[(grupo, url «ver todos», [(texto, detalle, url)])] de lo que el usuario puede ver (nucleo.paleta)."""
    from .paleta import LISTAS

    if len(q) < paleta.minimo():
        return []
    return [(g["titulo"], _url(LISTAS[g["clave"]], q=q) if g["clave"] in LISTAS else "",
             [(r["titulo"], r["detalle"], r["url"]) for r in g["resultados"]])
            for g in paleta.buscar(request, q)]  # fmt: skip


def buscar(request):
    if not es_interno(request.user):
        return permisos.sin_permiso(request)
    q = request.GET.get("q", "").strip()[:100]
    grupos = _resultados(request, q)
    if quiere_json(request):
        return JsonResponse({"ok": True, "q": q, "resultados": [
            {"grupo": g, "elementos": [{"texto": t, "detalle": d, "url": url} for t, d, url in filas]}
            for g, _, filas in grupos]})  # fmt: skip
    return render(request, "nucleo/buscar.html", {"q": q, "grupos": grupos, "limite": paleta.limite(),
                                                 "minimo": paleta.minimo()})  # fmt: skip


# Aviso del encabezado


def pendientes(request) -> list[tuple[str, int, str]]:
    """[(texto, número, url)] de lo que le toca al usuario: sus acciones vencidas y lo que puede autorizar."""
    u = request.user
    lista = []
    if _puede(u, "crm"):
        n = _oportunidades_vencidas(request, solo_mias=True).count()
        if n:
            lista.append((f"Acci{'ón' if n == 1 else 'ones'} de CRM vencida{'s' if n != 1 else ''}", n,
                          _url("comercial:crm", vencidas="1")))  # fmt: skip
    lista += _faltantes(request)
    if permisos.puede(u, "cotizaciones.ver"):
        from comercial.visitas_portal import visitas_por_atender

        n = visitas_por_atender(u).count()
        if n:
            lista.append((f"Visita{'s' if n != 1 else ''} pedida{'s' if n != 1 else ''} desde el portal", n,
                          _url("comercial:solicitudes_portal", clase="visita")))  # fmt: skip
    from comercial import duplicadas

    if duplicadas.puede_revisar(u):
        # Una por cotización, aunque se parezca a varias: es lo que Dirección y Administración deciden.
        n = (filtrar_por_empresa(duplicadas.pendientes(u), request, "cotizacion__razon_social")
             .values("cotizacion").distinct().count())  # fmt: skip
        if n:
            lista.append((f"Cotizaci{'ones duplicadas' if n != 1 else 'ón duplicada'} por revisar", n,
                          _url("comercial:alertas_duplicadas")))  # fmt: skip
    if _puede(u, "remisiones") and puede_accion(u, "inventario", "editar"):
        from nucleo.alcance import remisiones_visibles
        from operacion.models import Remision, salidas_pendientes

        n = salidas_pendientes(filtrar_por_empresa(remisiones_visibles(u, Remision.objects.all()), request)).count()
        if n:
            lista.append((f"Remisi{'ones' if n != 1 else 'ón'} con salida de almacén pendiente", n,
                          _url("operacion:remisiones", estado="salida_pendiente")))  # fmt: skip
    if bandera(u, "autorizar_compra"):
        from djangom.compras.models import OrdenCompra

        from abasto.models import SolicitudCompra
        from nucleo.alcance import solicitudes_visibles

        n = filtrar_por_empresa(solicitudes_visibles(u, SolicitudCompra.objects.filter(estado="pendiente")), request).count()
        if n:
            lista.append((f"Solicitud{'es' if n != 1 else ''} de compra por autorizar", n,
                          _url("compras:solicitudes", estado="pendiente")))  # fmt: skip
        n = filtrar_por_empresa(OrdenCompra.objects.filter(estado="borrador"), request, "coebsa__razon_social").count()
        if n:
            lista.append((f"Orden{'es' if n != 1 else ''} de compra por autorizar", n,
                          _url("compras:ordenes", estado="borrador")))  # fmt: skip
    lista += _solicitudes_de_producto(u)
    return lista


def _solicitudes_de_producto(u) -> list[tuple[str, int, str]]:
    """Productos pedidos desde una cotización: Dirección ve los que debe aprobar; Almacén (quien edita productos), los ya
    aprobados a los que les falta clave o precio."""
    from catalogos.models import EstadoSolicitudProducto as Estado
    from catalogos.models import SolicitudProducto

    lista = []
    if bandera(u, "es_direccion"):
        n = SolicitudProducto.objects.filter(estado=Estado.PENDIENTE).count()
        if n:
            lista.append((f"Producto{'s' if n != 1 else ''} nuevo{'s' if n != 1 else ''} por aprobar", n,
                          _url("configuracion:solicitudes_producto")))  # fmt: skip
    if permisos.puede(u, "productos.ver") and puede_accion(u, "productos", "editar"):
        n = sum(1 for s in SolicitudProducto.objects.filter(estado=Estado.APROBADA).select_related("producto")
                if s.por_completar)  # fmt: skip
        if n:
            lista.append((f"Producto{'s' if n != 1 else ''} aprobado{'s' if n != 1 else ''} por completar "
                          f"(clave, precio y datos)", n, _url("catalogos:productos", solicitud="completar")))  # fmt: skip
    return lista


def _faltantes(request) -> list[tuple[str, int, str]]:
    """«Falta material» del taller: Compras ve lo que aún no tiene solicitud; el vendedor, lo pendiente de sus OT."""
    u = request.user
    if not _puede(u, "ordenes_trabajo"):
        return []
    from operacion.models import EstadoFaltante, EstadoOT, FaltanteOT

    base = filtrar_por_empresa(FaltanteOT.objects.filter(estado=EstadoFaltante.PENDIENTE), request,
                               "orden_trabajo__razon_social")  # fmt: skip
    grupos = [(base.filter(orden_trabajo__vendedor=u), "en tus órdenes")]
    if bandera(u, "autorizar_compra"):
        grupos.insert(0, (base.filter(solicitud__isnull=True), "por pedir a compras"))
    lista = []
    # Material que llegó (faltante atendido por la recepción) y la OT aún espera: el taller debe reanudarla.
    llegados = filtrar_por_empresa(
        FaltanteOT.objects.filter(estado=EstadoFaltante.ATENDIDO, resolucion__startswith="Material recibido en",
                                  orden_trabajo__estado=EstadoOT.ESPERANDO_MATERIAL),
        request, "orden_trabajo__razon_social")  # fmt: skip
    ots = list(llegados.values_list("orden_trabajo_id", flat=True).distinct()[:2])
    if ots:
        n = llegados.count()
        url = _url("operacion:ot_detalle", ots[0]) + "#faltantes" if len(ots) == 1 else _url(
            "operacion:ordenes_trabajo", lista="1", faltante="1")
        lista.append((f"Material recibido por reanudar ({n} faltante{'s' if n != 1 else ''})", n, url))
    for qs, cola in grupos:
        ots = list(qs.values_list("orden_trabajo_id", flat=True).distinct()[:2])
        n = qs.count()
        if n:
            # Un solo faltante abre su OT; varios, el listado de OT con faltantes.
            url = _url("operacion:ot_detalle", ots[0]) + "#faltantes" if len(ots) == 1 else _url(
                "operacion:ordenes_trabajo", lista="1", faltante="1")
            lista.append((f"Faltante{'s' if n != 1 else ''} de material {cola}", n, url))
    return lista


def avisos(request):
    if not es_interno(request.user):
        return permisos.sin_permiso(request)
    lista = pendientes(request)
    return render(request, "nucleo/_avisos.html", {"pendientes": lista, "total": sum(n for _, n, _ in lista)})
