"""Costos de venta: una fila por venta, su revisión (costo real contra estimado, compras de cada pieza) y el cobro.

Ver pide «costos.ver» (Dirección, Administración, Compras en solo lectura); confirmar y cobrar, «costos.editar».
"""

from django import forms
from django.core.exceptions import ValidationError
from django.db.models import Case, Count, F, IntegerField, Q, Sum, Value, When
from django.db.models.functions import Coalesce
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.views.decorators.http import require_POST
from djangom import permisos
from djangom.auditoria import historial
from djangom.compras.models import PartidaRecepcion
from djangom.formato import decimal_de
from djangom.inventario.models import Existencia
from djangom.pagos.fuentes import fuente_de
from djangom.pagos.models import Pago
from djangom.permisos import requiere
from djangom.sat import Moneda
from djangom.texto import buscar
from djangom.web.vistas import errores_de, paginar, responder

from abasto.servicios import costo_neto_de_ficha
from nucleo.empresa import filtrar_por_empresa
from nucleo.montos import margen
from nucleo.roles import puede_accion

from . import fichas, perdidas, servicios
from .comun import administra, consulta_sin_pagina, moneda_por_separado, periodo_opcional
from .forms import CobroForm
from .models import CostoVenta, EstadoRevision

REVISIONES = [("pendientes", "Pendientes"), ("confirmadas", "Confirmadas"), ("perdida", "Con pérdida (a revisar)"),
              ("todas", "Todas")]  # fmt: skip
# Una venta está en pérdida si su costo (el real, o el estimado mientras no se confirma) pasa de su ingreso.
CON_PERDIDA = Q(costo_vigente__gt=F("ingreso"), ingreso__gt=0)


def _solo_administracion(request):
    """Las ventas por costear y sus costos solo los ven Dirección y Administración; para los demás, 403."""
    if not administra(request.user):
        return permisos.sin_permiso(request, modulo="costos")
    return None


def _vigentes(request):
    qs = CostoVenta.objects.filter(cancelada_en__isnull=True).select_related(
        "cliente", "vendedor", "razon_social", "cotizacion__venta", "remision")  # fmt: skip
    qs = qs.annotate(costo_vigente=Coalesce("costo_real", "costo_estimado"))
    return filtrar_por_empresa(qs, request)


def filtrar(request, g=None):
    """(queryset, revisión, búsqueda, periodo) de la consulta `g` (request.GET si no se da): lista y contador de las
    vistas guardadas. Sin revisión elegida, las pendientes."""
    g = request.GET if g is None else g
    base = _vigentes(request)
    revision = g.get("revision", "pendientes")
    if revision not in dict(REVISIONES):
        revision = "pendientes"
    qs = base
    if revision == "pendientes":
        qs = base.exclude(estado_revision=EstadoRevision.CONFIRMADO)
    elif revision == "confirmadas":
        qs = base.filter(estado_revision=EstadoRevision.CONFIRMADO)
    elif revision == "perdida":
        qs = base.filter(CON_PERDIDA)
    q = g.get("q", "").strip()[:100]
    qs = buscar(qs, q, ["documento_folio", "cliente__nombre"])
    periodo = periodo_opcional(request, g)
    if periodo is not None:
        qs = qs.filter(fecha__range=(periodo.desde, periodo.hasta))
    return qs, revision, q, periodo


def contar(request, consulta) -> int:
    return filtrar(request, consulta)[0].count()


class FiltrosCostos(forms.Form):
    """Los filtros de request.GET con etiqueta legible, solo para los chips: quien filtra es filtrar()."""

    revision = forms.ChoiceField(label="Revisión", choices=REVISIONES, required=False)
    q = forms.CharField(label="Buscar", required=False)


@requiere("costos.ver")
def costos(request):
    if (negado := _solo_administracion(request)) is not None:
        return negado
    base = _vigentes(request)
    pendientes = base.exclude(estado_revision=EstadoRevision.CONFIRMADO)
    cifras = {
        "pendientes": pendientes.count(),
        "ingreso": moneda_por_separado(pendientes.values("moneda").annotate(total=Sum("ingreso"), n=Count("pk"))),
    }
    cifras["con_perdida"] = base.filter(CON_PERDIDA).count()
    qs, revision, q, periodo = filtrar(request)
    # Las ventas en pérdida van arriba: son las que hay que revisar.
    arriba = Case(When(CON_PERDIDA, then=Value(0)), default=Value(1), output_field=IntegerField())
    pagina = paginar(request, qs.annotate(orden_perdida=arriba).order_by("orden_perdida", "-fecha", "-pk"), 20)
    estados = servicios.estados_de_cobro(pagina)
    for c in pagina:
        c.cobro = estados[c.pk]
        c.en_perdida = c.ingreso > 0 and c.costo_vigente > c.ingreso
        c.margen_pct = margen(c.ingreso, c.costo_vigente) if c.en_perdida else None
        c.motivos = perdidas.motivos(c) if c.en_perdida else []
    total_pagina = moneda_por_separado(
        CostoVenta.objects.filter(pk__in=[c.pk for c in pagina]).values("moneda").annotate(total=Sum("ingreso"))
    )
    return render(request, "finanzas/costos/lista.html", {
        "pagina": pagina, "cifras": cifras, "revision": revision, "revisiones": REVISIONES, "q": q,
        "periodo": periodo, "total_pagina": total_pagina, "consulta": consulta_sin_pagina(request),
        "hay_filtros": bool(q) or revision != "pendientes" or periodo is not None,
        "form_filtros": FiltrosCostos(request.GET),
    })


def _filas_partidas(costo):
    """Cada partida con su costo inicial para el formulario y las últimas compras registradas de la pieza."""
    filas = []
    promedios = _promedios_de(costo)
    for p in costo.partidas.select_related("producto__ficha"):
        compras = []
        if p.producto_id:
            compras = list(
                PartidaRecepcion.objects.filter(partida__producto_id=p.producto_id)
                .select_related("recepcion__orden", "recepcion__coebsa")
                .order_by("-recepcion__fecha", "-pk")[:100]
            )
        filas.append({"partida": p, "inicial": _costo_inicial(p, costo.moneda, promedios), "compras": compras,
                      "importe_estimado": p.cantidad * p.costo_estimado_unitario})  # fmt: skip
    return filas


def _promedios_de(costo) -> dict:
    """{pk de producto: costo promedio en pesos} del almacén de la razón social de la venta."""
    if costo.moneda != Moneda.MXN or not costo.razon_social.almacen_id:
        return {}
    return dict(Existencia.objects.filter(
        almacen_id=costo.razon_social.almacen_id, costo_promedio__gt=0,
        producto__in=costo.partidas.filter(producto__isnull=False).values("producto"),
    ).values_list("producto_id", "costo_promedio"))  # fmt: skip


def _costo_inicial(partida, moneda, promedios):
    """El guardado; si no, lo último pagado por el producto si su moneda es la de la venta; si no, el del cierre; sin él,
    el promedio del almacén. En una venta en otra moneda no hay promedio: está en pesos y no se convierte a ciegas."""
    if partida.costo_real_unitario is not None:
        return partida.costo_real_unitario
    ficha = getattr(partida.producto, "ficha", None) if partida.producto_id else None
    if ficha is not None and ficha.costo_ultimo and ficha.moneda_costo == moneda:
        return costo_neto_de_ficha(ficha)
    return partida.costo_estimado_unitario or promedios.get(partida.producto_id, partida.costo_estimado_unitario)


@requiere("costos.ver")
def costo_detalle(request, pk):
    if (negado := _solo_administracion(request)) is not None:
        return negado
    costo = get_object_or_404(_vigentes(request).select_related("revisado_por"), pk=pk)
    utilidad_estimada = costo.ingreso - costo.costo_estimado
    puede_editar = puede_accion(request.user, "costos", "editar")
    margenes = {
        "margen_estimado": margen(costo.ingreso, costo.costo_estimado),
        "margen_real": margen(costo.ingreso, costo.costo_real) if costo.costo_real is not None else None,
    }  # fmt: skip
    puede_confirmar = puede_editar and costo.estado_revision != EstadoRevision.CONFIRMADO
    puede_corregir = puede_editar and costo.estado_revision == EstadoRevision.CONFIRMADO
    estado_cobro = servicios.estados_de_cobro([costo])[costo.pk]
    cobros = list(Pago.objects.filter(fuente_de(costo).filtro([costo.pk]), direccion="cobro").order_by("fecha", "pk"))
    puede_cobrar = puede_editar and estado_cobro.saldo > 0 and servicios.admite_cobro(costo)
    filas = _filas_partidas(costo)
    return render(request, "finanzas/costos/detalle.html", {
        "costo": costo, "motivos_perdida": perdidas.motivos(costo), "filas": filas, "puede_editar": puede_editar, "utilidad_estimada": utilidad_estimada,
        **margenes, "puede_confirmar": puede_confirmar, "puede_corregir": puede_corregir, "puede_cobrar": puede_cobrar,
        "estado_cobro": estado_cobro, "cobros": cobros,
        "form_cobro": CobroForm(initial={"monto": estado_cobro.saldo}) if puede_cobrar else None,
        "comisiones": costo.comisiones.filter(cancelada_en__isnull=True).select_related("vendedor", "esquema"),
        "miga": costo.documento_folio,
        "siguiente": fichas.siguiente_costo(puede_confirmar=puede_confirmar and bool(filas), puede_cobrar=puede_cobrar),
        **fichas.ficha_costo(request.user, costo, registros=historial(costo), utilidad_estimada=utilidad_estimada,
                             cobro=estado_cobro, ultimo_cobro=cobros[-1].fecha if cobros else None, **margenes),
    })  # fmt: skip


@require_POST
@requiere("costos.editar")
def confirmar(request, pk):
    if (negado := _solo_administracion(request)) is not None:
        return negado
    costo = get_object_or_404(_vigentes(request), pk=pk)
    destino = reverse("finanzas:costo_detalle", args=[costo.pk])
    reales = {}
    try:
        for p in costo.partidas.all():
            valor = decimal_de(request.POST.get(f"costo_{p.pk}", ""), 4, "El costo real")
            reales[p.pk] = (valor, request.POST.get(f"notas_{p.pk}", "").strip()[:2000])
        servicios.confirmar_costos(costo, request.user, reales)
    except ValidationError as error:
        return responder(request, destino, " ".join(error.messages), ok=False)
    return responder(request, destino, f"Se confirmaron los costos de {costo.documento_folio}.")


@require_POST
@requiere("costos.editar")
def corregir(request, pk):
    """Cambia el costo real de una venta ya confirmada. Pide el motivo y la bitácora guarda el antes y el después."""
    if (negado := _solo_administracion(request)) is not None:
        return negado
    costo = get_object_or_404(_vigentes(request), pk=pk)
    destino = reverse("finanzas:costo_detalle", args=[costo.pk])
    reales = {}
    try:
        for p in costo.partidas.all():
            valor = decimal_de(request.POST.get(f"costo_{p.pk}", ""), 4, "El costo real")
            reales[p.pk] = (valor, request.POST.get(f"notas_{p.pk}", "").strip()[:2000])
        servicios.corregir_costos(costo, request.user, reales, request.POST.get("motivo", ""))
    except ValidationError as error:
        return responder(request, destino, " ".join(error.messages), ok=False)
    return responder(request, destino, f"Se corrigieron los costos de {costo.documento_folio}.")


@require_POST
@requiere("costos.editar")
def cobro(request, pk):
    if (negado := _solo_administracion(request)) is not None:
        return negado
    costo = get_object_or_404(_vigentes(request), pk=pk)
    destino = reverse("finanzas:costo_detalle", args=[costo.pk])
    form = CobroForm(request.POST)
    if not form.is_valid():
        return responder(request, destino, errores_de(form), ok=False, form=form)
    d = form.cleaned_data
    try:
        servicios.registrar_cobro(costo, request.user, monto=d["monto"], fecha=d["fecha"], forma_pago=d["forma_pago"],
                                  referencia=d["referencia"], grupo=d["grupo"])  # fmt: skip
    except ValidationError as error:
        return responder(request, destino, " ".join(error.messages), ok=False)
    return responder(request, destino, f"Se registró el cobro de {costo.documento_folio}.")
