"""Compras › Facturas de proveedor (pendientes del 20 nov, bloque 5): lista con vencimiento y estado de pago, alta (con
su XML o capturada) con sus partidas, detalle con la comparación contra la orden y la recepción, pagos y cancelación,
e historial de compras por proveedor (exportable).

Ver pide «ordenes_compra.ver» y ver costos de compra (quien vende no las ve); capturar, pagar y cancelar,
«ordenes_compra.editar». Solo las de las empresas de la cuenta y, en la lista, las de la empresa activa. Escrituras por
abasto.servicios_facturas y djangom.compras.facturas.
"""

import uuid
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST
from djangom import permisos
from djangom.auditoria import historial as bitacora
from djangom.catalogo.models import Producto
from djangom.compras import facturas as dm_facturas
from djangom.compras.forms import PagoForm
from djangom.compras.models import EstadoFactura, FacturaProveedor
from djangom.compras.vistas import pagos_de
from djangom.documentos.forms import MotivoForm
from djangom.exportar import Columna, Metadatos, Tabla, respuesta_excel
from djangom.pagos.saldos import estado_de
from djangom.periodo import periodo_y_aviso
from djangom.permisos import requiere
from djangom.texto import buscar
from djangom.ui.registro import eventos_de_historial
from djangom.web.vistas import paginar, responder

from nucleo.alcance import ve_costos_de_compra
from nucleo.empresa import de_mis_empresas, empresa_por_defecto, filtrar_por_empresa
from nucleo.roles import puede_accion

from . import servicios_facturas
from .forms_facturas import FacturaCoebsaForm, FiltroFacturas, HistorialForm, PartidasFacturaFormSet

CERO = Decimal("0")


def _puede(usuario, accion: str) -> bool:
    return puede_accion(usuario, "ordenes_compra", accion) and ve_costos_de_compra(usuario)


def _sin_permiso(request):
    return permisos.sin_permiso(request, modulo="ordenes_compra")


def _visibles(request):
    return de_mis_empresas(FacturaProveedor.objects.select_related("proveedor", "coebsa__razon_social"),
                           request.user, "coebsa__razon_social")  # fmt: skip


def url_factura(factura) -> str:
    return reverse("compras:factura", args=[factura.pk])


@requiere("ordenes_compra.ver")
def facturas(request):
    if not _puede(request.user, "ver"):
        return _sin_permiso(request)
    filtro = FiltroFacturas(request.GET or None)
    hoy = timezone.localdate()
    qs = filtrar_por_empresa(_visibles(request), request, "coebsa__razon_social")
    q = (request.GET.get("q") or "").strip()[:80]
    if q:
        qs = buscar(qs, q, ["serie", "folio", "uuid", "proveedor__nombre"])
    if (request.GET.get("proveedor") or "").isdigit():
        qs = qs.filter(proveedor_id=request.GET["proveedor"])
    estado = request.GET.get("estado") or ""
    if estado == "vencidas":
        qs = qs.filter(estado__in=[EstadoFactura.POR_PAGAR, EstadoFactura.PAGADA_PARCIAL], vencimiento__lt=hoy)
    elif estado in EstadoFactura.values:
        qs = qs.filter(estado=estado)
    periodo, aviso = periodo_y_aviso(request.GET, hoy, defecto=None)
    if periodo is not None:
        qs = qs.filter(fecha__range=(periodo.desde, periodo.hasta))
    pagina = paginar(request, qs.order_by("-fecha", "-pk"), 50)
    for f in pagina.object_list:
        f.vencida = f.estado in (EstadoFactura.POR_PAGAR, EstadoFactura.PAGADA_PARCIAL) and f.vencimiento < hoy
    return render(request, "abasto/facturas/lista.html", {
        "pagina": pagina, "filtro": filtro, "q": q, "estado": estado, "periodo": periodo, "aviso_periodo": aviso,
        "hay_filtros": bool(q or estado or request.GET.get("proveedor") or periodo),
        "puede_capturar": _puede(request.user, "editar"),
        "consulta": "&".join(f"{k}={v}" for k, v in request.GET.items() if k != "pagina" and v),
    })  # fmt: skip


def _partidas_de(formset) -> list[dict]:
    return [f.cleaned_data for f in formset.forms if f.cleaned_data and not f.cleaned_data.get("vacia")]


@requiere("ordenes_compra.ver")
def nueva(request):
    if not _puede(request.user, "editar"):
        return _sin_permiso(request)
    inicial = {"fecha": timezone.localdate(), "razon_social": empresa_por_defecto(request)}
    if (request.GET.get("orden") or "").isdigit():
        inicial["ordenes"] = [int(request.GET["orden"])]
    form = FacturaCoebsaForm(request.POST or None, request.FILES or None, initial=inicial, usuario=request.user)
    partidas = PartidasFacturaFormSet(request.POST or None, prefix="partidas")
    if request.method == "POST" and form.is_valid() and partidas.is_valid():
        d = form.cleaned_data
        try:
            factura = servicios_facturas.registrar(
                request.user, d["razon_social"], form.datos(), ordenes=d["ordenes"], xml=d.get("xml"),
                pdf=d.get("pdf"), partidas=_partidas_de(partidas),
            )  # fmt: skip
        except ValidationError as error:
            for campo, mensajes in (error.message_dict.items() if hasattr(error, "error_dict") else [(None, error.messages)]):
                form.add_error(campo if campo in form.fields else None, mensajes)
        else:
            mensaje = f"Se registró la {factura.titulo.lower()}."
            if factura.avisos:
                mensaje += f" Revisa: {factura.avisos[0]}"
            return responder(request, url_factura(factura), mensaje)
    return render(request, "abasto/facturas/nueva.html", {
        "form": form, "partidas": partidas,
        "productos": Producto.objects.filter(activo=True).order_by("codigo").values_list("codigo", "nombre")[:1000],
    })  # fmt: skip


def _obtener(request, pk):
    if not _puede(request.user, "ver"):
        return None
    return get_object_or_404(_visibles(request), pk=pk)


@requiere("ordenes_compra.ver")
def detalle(request, pk):
    factura = _obtener(request, pk)
    if factura is None:
        return _sin_permiso(request)
    estado = estado_de(factura)
    saldo = CERO if factura.estado == EstadoFactura.CANCELADA else estado.saldo
    editar = _puede(request.user, "editar")
    recepciones = list(factura.recepciones_coebsa.select_related("recepcion__orden"))
    return render(request, "abasto/facturas/detalle.html", {
        "factura": factura, "razon": getattr(getattr(factura, "coebsa", None), "razon_social", None),
        "pagado": estado.pagado, "saldo": saldo,
        "vencida": saldo > 0 and factura.vencimiento < timezone.localdate(),
        "ordenes": list(factura.ordenes.all()), "comparativo": servicios_facturas.comparativo(factura),
        "recepciones": recepciones, "pagos": pagos_de([factura]),
        "registros": eventos_de_historial(bitacora(factura)[:30]),
        "puede_pagar": editar and factura.vigente and saldo > 0,
        "puede_cancelar": editar and factura.vigente and not estado.pagado,
        "form_pago": PagoForm(initial={"monto": saldo, "fecha": timezone.localdate(), "grupo": uuid.uuid4()}),
        "form_cancelar": MotivoForm(), "miga": factura.numero,
    })  # fmt: skip


@require_POST
@requiere("ordenes_compra.editar")
def pagar(request, pk):
    factura = _obtener(request, pk)
    if factura is None or not _puede(request.user, "editar"):
        return _sin_permiso(request)
    form = PagoForm(request.POST)
    if not form.is_valid():
        return responder(request, url_factura(factura), "Revisa los datos del pago.", ok=False)
    d = form.cleaned_data
    try:
        filas = dm_facturas.pagar_factura(factura, request.user, d["monto"], fecha=d["fecha"],
                                          forma_pago=d["forma_pago"], referencia=d["referencia"], notas=d["notas"],
                                          grupo=d["grupo"])  # fmt: skip
    except ValidationError as error:
        return responder(request, url_factura(factura), " ".join(error.messages), ok=False)
    return responder(request, url_factura(factura), f"Se registró el pago {filas[0].folio}.", ancla="pagos")


@require_POST
@requiere("ordenes_compra.editar")
def cancelar(request, pk):
    factura = _obtener(request, pk)
    if factura is None or not _puede(request.user, "editar"):
        return _sin_permiso(request)
    form = MotivoForm(request.POST)
    if not form.is_valid():
        return responder(request, url_factura(factura), "Escribe el motivo de la cancelación.", ok=False)
    try:
        factura = dm_facturas.cancelar_factura(factura, request.user, form.cleaned_data["motivo"])
    except ValidationError as error:
        return responder(request, url_factura(factura), " ".join(error.messages), ok=False)
    return responder(request, url_factura(factura), f"Se canceló la {factura.titulo.lower()}.")


COLUMNAS_HISTORIAL = [
    Columna("fecha", "Fecha", "fecha"), Columna("numero", "Factura"), Columna("codigo", "Clave"),
    Columna("descripcion", "Descripción", ancho=40), Columna("cantidad", "Cantidad", "decimal", decimales=4),
    Columna("costo", "Costo unitario", "decimal", decimales=4), Columna("importe", "Importe", "decimal", decimales=2),
    Columna("moneda", "Moneda"), Columna("estado", "Estado"),
]  # fmt: skip


@requiere("ordenes_compra.ver")
def historial(request):
    """Lo facturado por un proveedor en el periodo (por defecto, este año), renglón por renglón; ?exportar=xlsx."""
    if not _puede(request.user, "ver"):
        return _sin_permiso(request)
    form = HistorialForm(request.GET or None)
    periodo, aviso = periodo_y_aviso(request.GET, timezone.localdate(), defecto="este_anio")
    filas, totales = [], {}
    if form.is_valid():
        from nucleo.empresa import empresa_activa

        proveedor = form.cleaned_data["proveedor"]
        filas = servicios_facturas.historial(proveedor, periodo.desde, periodo.hasta, empresa_activa(request))
        visibles = set(_visibles(request).values_list("pk", flat=True))
        filas = [f for f in filas if f["factura"].pk in visibles]
        for f in filas:
            totales[f["moneda"]] = totales.get(f["moneda"], CERO) + (f["importe"] or CERO)
        if request.GET.get("exportar") == "xlsx":
            tabla = Tabla("Historial de compras", COLUMNAS_HISTORIAL, filas, subtitulo=str(proveedor), periodo=periodo,
                          hoja="Compras")  # fmt: skip
            return respuesta_excel(tabla, f"Compras a {proveedor.nombre[:40]}",
                                   metadatos=Metadatos(por=request.user.get_full_name() or request.user.get_username()))  # fmt: skip
    return render(request, "abasto/facturas/historial.html", {
        "form": form, "filas": filas, "totales": sorted(totales.items()), "periodo": periodo, "aviso_periodo": aviso,
        "consulta": "&".join(f"{k}={v}" for k, v in request.GET.items() if k != "exportar" and v),
    })  # fmt: skip


def compras_de_producto(usuario, producto) -> list[dict] | None:
    """Para la pestaña «Compras» del producto: None si la cuenta no ve costos de compra."""
    if not ve_costos_de_compra(usuario) or not puede_accion(usuario, "ordenes_compra", "ver"):
        return None
    return servicios_facturas.compras_de_producto(producto, usuario)

