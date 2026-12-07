"""Comisiones por periodo (mes o rango) y vendedor, cierre de periodo, pago y esquemas.

Ver pide «comisiones.ver»; Ventas solo ve las suyas (matriz «P»). Cerrar, pagar y esquemas: Dirección o
Administración (banderas es_direccion / es_admin).
"""

from datetime import date

from django import forms
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db.models import Count, Sum
from django.http import HttpResponseNotAllowed
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_http_methods, require_POST
from djangom import periodo as dm_periodo
from djangom import permisos
from djangom.exportar import Columna, Metadatos, Tabla, respuesta_excel
from djangom.permisos import requiere
from djangom.web.vistas import paginar, responder

from nucleo.empresa import filtrar_por_empresa

from . import servicios
from .comun import administra, consulta_sin_pagina, solo_propias
from .forms import EsquemaForm, exigir_tramos, tramos_formset
from .models import Comision, EsquemaComision, PeriodoComision, TipoEsquema

COLUMNAS = [
    Columna("periodo", "Periodo", "fecha"), Columna("folio", "Venta"), Columna("cliente", "Cliente"),
    Columna("vendedor", "Vendedor"), Columna("base", "Base"), Columna("monto_base", "Monto base MXN", "dinero"),
    Columna("porcentaje", "Porcentaje", "decimal"), Columna("comision", "Comisión MXN", "dinero"),
    Columna("estado", "Estado"),
]  # fmt: skip


def _nombre(u) -> str:
    return (u.get_full_name() or u.get_username()) if u else "—"


def _visibles(request):
    qs = Comision.objects.filter(cancelada_en__isnull=True).select_related(
        "vendedor", "esquema", "costo_venta__cliente", "costo_venta__razon_social"
    )
    qs = filtrar_por_empresa(qs, request, "costo_venta__razon_social")
    if solo_propias(request.user, "comisiones"):
        qs = qs.filter(vendedor=request.user)
    return qs


def _otro_periodo(periodo) -> bool:
    """El periodo siempre va (por defecto, el mes en curso): solo cuenta como filtro si es otro."""
    defecto = dm_periodo.periodo_de({}, defecto="mes")
    return (periodo.desde, periodo.hasta) != (defecto.desde, defecto.hasta)


def filtrar(request, g=None):
    """(queryset, periodo, vendedor) de la consulta `g` (request.GET si no se da), con el alcance del usuario: lista,
    Excel y contador de las vistas guardadas. El filtro de vendedor solo lo usa quien administra."""
    g = request.GET if g is None else g
    periodo = dm_periodo.periodo_de(g, defecto="mes")
    qs = _visibles(request).filter(periodo__range=(periodo.desde.replace(day=1), periodo.hasta))
    vendedor = g.get("vendedor", "")
    if vendedor.isdigit() and administra(request.user):
        qs = qs.filter(vendedor_id=int(vendedor))
    return qs.order_by("-periodo", "vendedor__first_name", "-pk"), periodo, vendedor


def contar(request, consulta) -> int:
    return filtrar(request, consulta)[0].count()


def _vendedores():
    ids = Comision.objects.values_list("vendedor", flat=True).distinct()
    return get_user_model().objects.filter(pk__in=ids).order_by("first_name", "username")


class FiltrosComisiones(forms.Form):
    """El filtro de vendedor con etiqueta legible, solo para los chips (el periodo tiene su propio selector)."""

    vendedor = forms.ChoiceField(label="Vendedor", required=False,
                                 choices=lambda: [(str(u.pk), _nombre(u)) for u in _vendedores()])  # fmt: skip

    def __init__(self, datos, *, es_admin: bool):
        super().__init__(datos)
        if not es_admin:
            del self.fields["vendedor"]


@require_http_methods(["GET", "HEAD", "POST"])
@requiere("comisiones.ver")
def comisiones(request):
    """Por POST solo el Excel de las elegidas («ids»), dentro de la misma consulta y alcance."""
    if request.method == "POST" and request.GET.get("formato") != "xlsx":
        return HttpResponseNotAllowed(["GET", "HEAD"])
    qs, periodo, vendedor = filtrar(request)
    es_admin = administra(request.user)
    vendedores = list(_vendedores()) if es_admin else []
    if request.method == "POST":
        qs = qs.filter(pk__in=[i for i in request.POST.getlist("ids") if i.isdigit()])
    if request.GET.get("formato") == "xlsx":
        filas = [{"periodo": c.periodo, "folio": c.costo_venta.documento_folio, "cliente": c.costo_venta.cliente.nombre,
                  "vendedor": _nombre(c.vendedor), "base": c.get_base_calculo_display(), "monto_base": c.monto_base,
                  "porcentaje": c.porcentaje_aplicado, "comision": c.monto_comision, "estado": c.get_estado_display()}
                 for c in qs]  # fmt: skip
        tabla = Tabla("Comisiones", COLUMNAS, filas, periodo=periodo, totales={
            "periodo": None, "folio": "Total", "monto_base": sum(f["monto_base"] for f in filas),
            "comision": sum(f["comision"] for f in filas)})  # fmt: skip
        return respuesta_excel(tabla, "Comisiones", metadatos=Metadatos(por=_nombre(request.user)))
    totales = qs.aggregate(base=Sum("monto_base"), comision=Sum("monto_comision"), n=Count("pk"))
    por_vendedor = (qs.values("vendedor__first_name", "vendedor__last_name", "vendedor__username")
                    .annotate(n=Count("pk"), comision=Sum("monto_comision")).order_by("-comision"))  # fmt: skip
    mes_cerrable = None
    if periodo.modo == "mes" and es_admin:
        inicio = periodo.desde
        cerrado = PeriodoComision.objects.filter(periodo=inicio).first()
        mes_cerrable = {"periodo": inicio, "cerrado": cerrado,
                        "terminado": inicio < timezone.localdate().replace(day=1)}  # fmt: skip
    return render(request, "finanzas/comisiones/lista.html", {
        "periodo": periodo, "pagina": paginar(request, qs, 20), "totales": totales, "por_vendedor": por_vendedor,
        "es_admin": es_admin, "vendedores": vendedores, "vendedor": vendedor, "mes_cerrable": mes_cerrable,
        "consulta": consulta_sin_pagina(request), "ve_costos": permisos.puede(request.user, "costos.ver"),
        "hay_filtros": bool(es_admin and vendedor) or _otro_periodo(periodo),
        "form_filtros": FiltrosComisiones(request.GET, es_admin=es_admin),
    })


def _solo_admin(request):
    if not administra(request.user):
        return permisos.sin_permiso(request, modulo="comisiones")
    return None


@require_POST
@requiere("comisiones.editar")
def cerrar(request):
    if (negado := _solo_admin(request)) is not None:
        return negado
    destino = reverse("finanzas:comisiones")
    try:
        mes = date.fromisoformat(request.POST.get("periodo", ""))
        cierre = servicios.cerrar_periodo(mes, request.user)
    except ValueError:
        return responder(request, destino, "Elige un mes válido.", ok=False)
    except ValidationError as error:
        return responder(request, destino, " ".join(error.messages), ok=False)
    n = cierre.comisiones
    texto = f"Se cerró el periodo: {n} comisi{'ón confirmada' if n == 1 else 'ones confirmadas'}."
    return responder(request, f"{destino}?mes={mes:%Y-%m}", texto)


@require_POST
@requiere("comisiones.editar")
def pagar(request, pk):
    if (negado := _solo_admin(request)) is not None:
        return negado
    comision = get_object_or_404(_visibles(request), pk=pk)
    destino = f"{reverse('finanzas:comisiones')}?mes={comision.periodo:%Y-%m}"
    try:
        servicios.marcar_pagada(comision, request.user)
    except ValidationError as error:
        return responder(request, destino, " ".join(error.messages), ok=False)
    return responder(request, destino, f"Comisión de {comision.costo_venta.documento_folio} marcada como pagada.")


@requiere("comisiones.ver")
def esquemas(request):
    if (negado := _solo_admin(request)) is not None:
        return negado
    lista = EsquemaComision.objects.select_related("vendedor").prefetch_related("tramos").order_by("-activo", "nombre")
    return render(request, "finanzas/comisiones/esquemas.html", {"esquemas": lista})


@requiere("comisiones.ver", editar="comisiones.editar")
def esquema_form(request, pk=None):
    if (negado := _solo_admin(request)) is not None:
        return negado
    esquema = get_object_or_404(EsquemaComision, pk=pk) if pk else None
    form = EsquemaForm(request.POST or None, instance=esquema)
    tramos = tramos_formset(request.POST or None, instance=esquema)
    contexto = {"form": form, "esquema": esquema, "tramos": tramos}
    if request.method == "POST":
        # El tabulador solo se valida si el esquema lo usa: los demás tipos no mandan tramos.
        con_tabulador = form.is_valid() and form.cleaned_data["tipo"] == TipoEsquema.TABULADOR
        if con_tabulador and tramos.is_valid():
            exigir_tramos(form, tramos)
        if form.is_valid() and (not con_tabulador or tramos.is_valid()):
            esquema = servicios.guardar_esquema(form, request.user, tramos if con_tabulador else None)
            return responder(request, reverse("finanzas:esquemas"), f"Se guardó el esquema «{esquema.nombre}».")
        return render(request, "finanzas/comisiones/esquema_form.html", contexto, status=422)
    return render(request, "finanzas/comisiones/esquema_form.html", contexto)


