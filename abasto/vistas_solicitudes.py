"""Solicitudes de compra: bandeja, detalle con sus acciones, alta manual, reposición a mínimos y «Generar orden de
compra» agrupando por proveedor.

Ver pide «ordenes_compra.ver» (Ventas también ve la bandeja, como en el original; Almacén ya no, pedido del 2026-11-06). Autorizar, cotizar,
rechazar y cancelar piden la bandera «autorizar_compra» (cancelar, también quien la pidió); alta manual,
«solicitar_compra»; mínimos y generar órdenes, «crear» en órdenes de compra. La orden solo se genera de una solicitud
autorizada. Todo escribe por abasto.servicios.
"""

from django.core.exceptions import ValidationError
from django.db.models import Case, IntegerField, Value, When
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST
from djangom import permisos
from djangom.auditoria import historial
from djangom.contactos.models import Contacto
from djangom.periodo import CLAVES_PERIODO, periodo_y_aviso
from djangom.permisos import requiere
from djangom.texto import buscar
from djangom.web.vistas import id_entero, paginar, responder

from nucleo import roles
from nucleo.alcance import ordenes_visibles, ots_visibles, solicitudes_visibles
from nucleo.empresa import de_mis_empresas, empresa_activa, empresa_por_defecto, filtrar_por_empresa
from operacion.fichas import siguiente_unica

from . import fichas, servicios
from .chips import FiltrosSolicitudes
from .forms_compras import MotivoForm, SolicitudForm, proveedores
from .models import POR_ATENDER, EstadoSolicitud, OrigenSolicitud, SolicitudCompra, Urgencia
from .vistas_comunes import consulta_sin

S = EstadoSolicitud
ORDEN_CICLO = [S.PENDIENTE, S.EN_COTIZACION, S.AUTORIZADA, S.EN_COMPRA, S.ORDENADA, S.RECIBIDA, S.SURTIDA, S.RECHAZADA,
               S.CANCELADA]  # fmt: skip
TONOS = {S.PENDIENTE: "aviso", S.RECIBIDA: "bien", S.SURTIDA: "bien", S.RECHAZADA: "error", S.CANCELADA: "neutro"}
CAMPOS_BUSQUEDA = ["folio", "cliente__nombre", "partidas__codigo", "partidas__descripcion", "orden_trabajo__folio"]
POR_RESOLVER = [S.PENDIENTE, S.EN_COTIZACION, S.AUTORIZADA]
POR_GENERAR = [S.AUTORIZADA]
ACCIONES = {
    S.AUTORIZADA: "Autorizar",
    S.EN_COTIZACION: "En cotización",
    S.RECHAZADA: "Rechazar",
    S.CANCELADA: "Cancelar",
}


def tono(estado: str) -> str:
    return TONOS.get(estado, "activo")


def para(s) -> str:
    if s.cliente_id:
        return s.cliente.nombre
    if s.orden_trabajo_id:
        return f"OT {s.orden_trabajo.folio}"
    return "Inventario"


def producto(s) -> str:
    partidas = list(s.partidas.all())
    if not partidas:
        return "—"
    primera = partidas[0]
    texto = f"{primera.codigo} · {primera.descripcion}" if primera.codigo else primera.descripcion
    return f"{texto} +{len(partidas) - 1}" if len(partidas) > 1 else texto


def _base(request):
    return solicitudes_visibles(request.user, filtrar_por_empresa(
        SolicitudCompra.objects.select_related("solicitante", "cliente", "orden_trabajo", "razon_social",
                                               "proveedor_sugerido").prefetch_related("partidas"),
        request,
    ))  # fmt: skip


def filtrar(request, g=None):
    """(consulta sin ordenar, filtros, periodo, aviso); `g` es request.GET o la consulta de una vista guardada."""
    g = request.GET if g is None else g
    filtros = {
        "q": (g.get("q") or "").strip()[:120],
        "estado": g.get("estado") if g.get("estado") in S.values else "",
        "urgencia": g.get("urgencia") if g.get("urgencia") in Urgencia.values else "",
        "origen": g.get("origen") if g.get("origen") in OrigenSolicitud.values else "",
    }
    periodo, aviso = periodo_y_aviso(g, timezone.localdate(), defecto=None)
    qs = _base(request)
    for campo in ("estado", "urgencia", "origen"):
        if filtros[campo]:
            qs = qs.filter(**{campo: filtros[campo]})
    if periodo is not None:
        qs = qs.filter(fecha__range=(periodo.desde, periodo.hasta))
    if filtros["q"]:
        qs = buscar(qs, filtros["q"], CAMPOS_BUSQUEDA).distinct()
    return qs, filtros, periodo, aviso


def contar(request, consulta) -> int:
    """Número de una pestaña de vistas: mismo alcance que la bandeja (empresa activa y filtros), sin su orden."""
    return filtrar(request, consulta)[0].count()


@requiere("ordenes_compra.ver")
def solicitudes(request):
    qs, filtros, periodo, aviso = filtrar(request)
    ciclo = Case(*[When(estado=e, then=Value(i)) for i, e in enumerate(ORDEN_CICLO)], output_field=IntegerField())
    urgente = Case(When(urgencia=Urgencia.URGENTE, then=Value(0)), default=Value(1), output_field=IntegerField())
    qs = qs.annotate(_ciclo=ciclo, _urgente=urgente).order_by("_ciclo", "_urgente", "fecha", "creado")
    pagina = paginar(request, qs, 25)
    hoy = timezone.localdate()
    filas = [
        {"s": s, "producto": producto(s), "para": para(s), "tono": tono(s.estado),
         "dias": (hoy - s.fecha).days if s.estado in POR_ATENDER else None}
        for s in pagina
    ]  # fmt: skip
    sin_periodo = consulta_sin(request, {*CLAVES_PERIODO, "pagina"})
    return render(request, "abasto/compras/solicitudes.html", {
        "pagina": pagina, "filas": filas, "filtros": filtros, "periodo": periodo, "aviso_periodo": aviso,
        "estados": S.choices, "urgencias": Urgencia.choices, "origenes": OrigenSolicitud.choices,
        "sin_periodo": sin_periodo, "con_periodo": f"{sin_periodo}&periodo=este_mes" if sin_periodo else "periodo=este_mes",
        "consulta": consulta_sin(request, {"pagina"}),
        "hay_filtros": any(filtros.values()) or periodo is not None,
        "puede_solicitar": roles.bandera(request.user, "solicitar_compra"),
        "puede_generar": roles.puede_accion(request.user, "ordenes_compra", "crear"),
        "form_chips": FiltrosSolicitudes(request.GET),
    })  # fmt: skip


def _ordenes_de(solicitud):
    from djangom.compras.models import OrdenCompra

    return OrdenCompra.objects.filter(partidas__solicitudes__solicitud=solicitud).distinct().order_by("pk")


def acciones_de(usuario, s) -> dict:
    atiende = roles.bandera(usuario, "autorizar_compra")
    propia = s.solicitante_id == usuario.pk
    transiciones = [
        (destino, texto) for destino, texto in ACCIONES.items()
        if s.puede_pasar_a(destino) and (atiende or (destino == S.CANCELADA and propia))
        and not (destino in (S.AUTORIZADA, S.EN_COTIZACION, S.RECHAZADA) and s.estado not in POR_RESOLVER)
    ]  # fmt: skip
    return {
        "transiciones": [(d, t) for d, t in transiciones if d not in (S.RECHAZADA, S.CANCELADA)],
        "rechazar": any(d == S.RECHAZADA for d, _ in transiciones),
        "cancelar": any(d == S.CANCELADA for d, _ in transiciones),
        "urgente": s.estado in POR_ATENDER and (atiende or propia),
        "generar": s.estado in POR_GENERAR and roles.puede_accion(usuario, "ordenes_compra", "crear"),
    }


@requiere("ordenes_compra.ver")
def solicitud_detalle(request, pk):
    s = get_object_or_404(solicitudes_visibles(request.user, de_mis_empresas(SolicitudCompra.objects.select_related(
        "solicitante", "cliente", "orden_trabajo", "cotizacion", "razon_social", "proveedor_sugerido", "atendida_por"),
        request.user)), pk=pk)  # fmt: skip
    partidas = list(s.partidas.select_related("producto"))
    ordenes = list(ordenes_visibles(request.user, _ordenes_de(s)).select_related("proveedor"))
    acciones = acciones_de(request.user, s)
    dias = (timezone.localdate() - s.fecha).days
    permitidas = {**dict.fromkeys((d for d, _ in acciones["transiciones"]), True), "generar": acciones["generar"]}
    return render(request, "abasto/compras/solicitud_detalle.html", {
        "s": s, "partidas": partidas, "para": para(s), "tono": tono(s.estado), "dias": dias, "ordenes": ordenes,
        "acciones": acciones, "form_motivo": MotivoForm(), "miga": s.folio,
        "siguiente": siguiente_unica(permitidas, (S.AUTORIZADA, "generar")),
        **fichas.ficha_solicitud(request.user, s, tono=tono(s.estado), dias=dias, para=para(s), partidas=partidas,
                                 ordenes=ordenes, registros=historial(s)),
    })  # fmt: skip


@require_POST
@requiere("ordenes_compra.ver")
def solicitud_estado(request, pk):
    s = get_object_or_404(solicitudes_visibles(request.user, de_mis_empresas(SolicitudCompra.objects.all(), request.user)), pk=pk)
    destino = request.POST.get("destino", "")
    acciones = acciones_de(request.user, s)
    permitidos = {d for d, _ in acciones["transiciones"]}
    permitidos |= {S.RECHAZADA} if acciones["rechazar"] else set()
    permitidos |= {S.CANCELADA} if acciones["cancelar"] else set()
    url = reverse("compras:solicitud_detalle", args=[s.pk])
    if destino not in permitidos:
        return responder(request, url, "No puedes hacer eso con esta solicitud.", ok=False)
    form = MotivoForm(request.POST) if destino in (S.RECHAZADA, S.CANCELADA) else None
    motivo = form.cleaned_data["motivo"] if form is not None and form.is_valid() else ""
    try:
        servicios.cambiar_estado_solicitud(s, request.user, destino, motivo)
    except ValidationError as error:
        return responder(request, url, error.messages[0], ok=False, form=form)
    return responder(request, url, f"La solicitud {s.folio} quedó {S(destino).label.lower()}.")


@require_POST
@requiere("ordenes_compra.ver")
def solicitud_urgente(request, pk):
    s = get_object_or_404(solicitudes_visibles(request.user, de_mis_empresas(SolicitudCompra.objects.all(), request.user)), pk=pk)
    url = reverse("compras:solicitud_detalle", args=[s.pk])
    if not acciones_de(request.user, s)["urgente"]:
        return responder(request, url, "No puedes cambiar la urgencia de esta solicitud.", ok=False)
    urgente = request.POST.get("urgente") == "1"
    try:
        servicios.marcar_urgente(s, request.user, urgente)
    except ValidationError as error:
        return responder(request, url, error.messages[0], ok=False)
    return responder(request, url, "Marcada como urgente." if urgente else "Ya no es urgente.")


@requiere("ordenes_compra.ver")
def solicitud_nueva(request):
    if not roles.bandera(request.user, "solicitar_compra"):
        return permisos.sin_permiso(request, modulo="ordenes_compra")
    form = SolicitudForm(request.POST or None, initial={"razon_social": empresa_por_defecto(request)})
    # Quien vende solo la liga a una OT suya.
    form.fields["orden_trabajo"].queryset = ots_visibles(request.user, form.fields["orden_trabajo"].queryset)
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        try:
            s = servicios.crear_solicitud(
                request.user, razon_social=d["razon_social"], partidas=d["partidas"], cliente=d["cliente"],
                orden_trabajo=d["orden_trabajo"], urgencia=d["urgencia"], notas=d["notas"],
                proveedor_sugerido=d["proveedor_sugerido"],
            )  # fmt: skip
        except ValidationError as error:
            form.add_error(None, error)
        else:
            url = reverse("compras:solicitud_detalle", args=[s.pk])
            return responder(request, url, f"Se registró la solicitud {s.folio}.")
    return render(request, "abasto/compras/solicitud_form.html", {"form": form},
                  status=422 if form.is_bound else 200)  # fmt: skip


def _empresa_de_minimos(request):
    """La activa; con «Todas», la dueña del almacén por defecto (COEBSA), donde nacieron los mínimos: la primera activa
    por orden alfabético (CDM) repondría un almacén que no maneja esos productos."""
    from djangom.inventario.models import Almacen

    from almacen.servicios import razon_de

    activa = empresa_activa(request)
    if activa is not None:
        return activa
    defecto = Almacen.objects.filter(por_defecto=True, activo=True).first()
    return (razon_de(defecto) if defecto else None) or empresa_por_defecto(request)


@require_POST
@requiere("ordenes_compra.ver")
def solicitar_minimos(request):
    if not roles.puede_accion(request.user, "ordenes_compra", "crear"):
        return permisos.sin_permiso(request, modulo="ordenes_compra")
    lista = reverse("compras:solicitudes")
    try:
        s = servicios.solicitud_por_minimos(request.user, razon_social=_empresa_de_minimos(request))
    except ValidationError as error:
        return responder(request, lista, error.messages[0], ok=False)
    n = s.partidas.count()
    url = reverse("compras:solicitud_detalle", args=[s.pk])
    return responder(
        request, url, f"Se registró la solicitud {s.folio} con {n} {'producto' if n == 1 else 'productos'}."
    )


def _aviso_sin_costo(ordenes) -> str:
    faltan = [p.descripcion[:40] for o in ordenes for p in servicios.partidas_sin_costo(o)]
    return f" Sin costo: {', '.join(faltan)}. Captúralo antes de mandarla a firma." if faltan else ""


@requiere("ordenes_compra.ver")
def generar_oc(request):
    """Marca solicitudes autorizadas y genera una orden en borrador por razón social y proveedor."""
    if not roles.puede_accion(request.user, "ordenes_compra", "crear"):
        return permisos.sin_permiso(request, modulo="ordenes_compra")
    qs = _base(request).filter(estado__in=POR_GENERAR).order_by("fecha", "pk")
    g = request.GET
    sugerido = g.get("sugerido", "")
    if sugerido == "sin":
        qs = qs.filter(proveedor_sugerido__isnull=True)
    elif id_entero(sugerido):
        qs = qs.filter(proveedor_sugerido_id=id_entero(sugerido))
    if g.get("urgencia") in Urgencia.values:
        qs = qs.filter(urgencia=g["urgencia"])
    error = ""
    marcadas = {id_entero(v) for v in request.POST.getlist("solicitudes") or g.getlist("solicitud")}
    elegido = id_entero(request.POST.get("proveedor") or "")
    if request.method == "POST":
        # Sin filtrar por estado: una marcada que dejó de estar autorizada se rechaza, no se salta en silencio.
        lista = list(_base(request).filter(pk__in=marcadas).order_by("fecha", "pk"))
        proveedor = proveedores().filter(pk=elegido).first() if elegido else None
        try:
            hechas = servicios.ocs_desde_solicitudes(request.user, lista, proveedor)
        except ValidationError as e:
            error = e.messages[0]
        else:
            aviso = _aviso_sin_costo(hechas)
            if len(hechas) == 1:
                url = reverse("compras:orden_detalle", args=[hechas[0].pk])
                return responder(request, url, f"Se generó la orden {hechas[0].folio} en borrador.{aviso}")
            folios = ", ".join(o.folio for o in hechas)
            return responder(request, reverse("compras:ordenes"),
                             f"Se generaron {len(hechas)} órdenes: {folios}.{aviso}")  # fmt: skip
    filas = [{"s": s, "producto": producto(s), "para": para(s), "tono": tono(s.estado),
              "pendiente": sum(p.por_ordenar for p in s.partidas.all())} for s in qs[:300]]  # fmt: skip
    sugeridos = Contacto.objects.filter(
        pk__in=_base(request).filter(estado__in=POR_GENERAR).values("proveedor_sugerido")
    ).order_by("nombre")
    return render(request, "abasto/compras/generar_oc.html", {
        "filas": filas, "marcadas": marcadas, "proveedores": proveedores(), "elegido": elegido, "error": error,
        "sugeridos": sugeridos, "sugerido": sugerido, "urgencia": g.get("urgencia", ""), "urgencias": Urgencia.choices,
        "hay_filtros": bool(sugerido or g.get("urgencia")),
    }, status=422 if error else 200)  # fmt: skip
