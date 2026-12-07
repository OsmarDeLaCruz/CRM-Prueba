"""Vistas de las facturas de proveedor: cuentas por pagar (listado con vencimiento y saldo, página, htmx y JSON),
exportar, alta por XML o a mano, detalle, pago y cancelación.

Lo pagado y el saldo de cada factura salen de djangom.pagos (`saldos.pagado_por_documento`, una consulta para toda la
página); la suma por moneda y el Excel lo anotan en la base (`vistas.con_pagado`), sin traer todas las facturas; la antigüedad de cuentas por pagar es la pantalla de pagos con `direccion=pago`, a la que se enlaza. Pagar
pide «pagos.administrar» además de ver la compra: sacar dinero es de quien responde por la caja.

Registrar, pagar y cancelar van por el ejecutor (`compras.registrar_factura`, `.pagar_factura`, `.cancelar_factura`);
los archivos subidos viajan en base64 en la entrada de la acción.
"""

import base64
import uuid
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db.models import Count, Sum
from django.http import JsonResponse
from django.shortcuts import render
from django.urls import NoReverseMatch, reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from djangom import acciones, permisos
from djangom.auditoria import historial
from djangom.conf import ajuste
from djangom.contactos.models import Contacto
from djangom.documentos.forms import MotivoForm, nombre_de_usuario
from djangom.exportar import CHUNK_EXPORTE, Columna, Metadatos, Tabla, respuesta_excel
from djangom.organizacion.activa import de_organizacion
from djangom.pagos.models import Direccion
from djangom.periodo import CLAVES_PERIODO, periodo_y_aviso
from djangom.permisos import requiere
from djangom.texto import buscar
from djangom.web.vistas import id_entero, paginar, quiere_json, responder

from .cfdi_recibido import maximo_bytes
from .forms import FacturaForm, PagoForm
from .models import EstadoFactura, FacturaProveedor
from .vistas import (
    HISTORIAL_MAX,
    con_adjuntos,
    con_pagado,
    consulta_sin,
    facturas_con_saldo,
    pagos_de,
    validacion_de,
)  # fmt: skip

CAMPOS_BUSQUEDA = ["busqueda", "proveedor__busqueda_fiscal"]  # serie, folio y UUID; el proveedor por su columna
FILTRO_ESTADO = {"pendientes": "Por pagar (todas)", "vencidas": "Vencidas"} | dict(EstadoFactura.choices)
CERO = Decimal("0")


def url_factura(factura) -> str:
    return reverse("djangom_compras:factura", args=[factura.pk])


def url_antiguedad() -> str:
    """La antigüedad de cuentas por pagar de djangom.pagos, si el proyecto la enruta."""
    try:
        return f"{reverse('djangom_pagos:antiguedad')}?direccion={Direccion.PAGO}"
    except NoReverseMatch:
        return ""


def filtrar(request):
    return filtrar_facturas(request.user, request.GET)


def filtrar_facturas(usuario, g):
    """(queryset, filtros, periodo, aviso) según ?q=, estado (por defecto las pendientes), proveedor y periodo sobre
    la fecha de la factura. Lo usa también compras.facturas."""
    estado = g.get("estado", "pendientes")
    f = {
        "q": (g.get("q") or "").strip()[:120],
        "estado": estado if estado in FILTRO_ESTADO or estado == "todas" else "pendientes",
        "proveedor": id_entero(g.get("proveedor") or ""),
    }
    periodo, aviso = periodo_y_aviso(g, timezone.localdate(), defecto=None)
    qs = de_organizacion(permisos.visibles(usuario, FacturaProveedor)).select_related("proveedor")
    pendientes = [EstadoFactura.POR_PAGAR, EstadoFactura.PAGADA_PARCIAL]
    if f["estado"] == "pendientes":
        qs = qs.filter(estado__in=pendientes)
    elif f["estado"] == "vencidas":
        qs = qs.filter(estado__in=pendientes, vencimiento__lt=timezone.localdate())
    elif f["estado"] != "todas":
        qs = qs.filter(estado=f["estado"])
    if f["proveedor"]:
        qs = qs.filter(proveedor_id=f["proveedor"])
    if periodo is not None:
        qs = qs.filter(fecha__range=(periodo.desde, periodo.hasta))
    if f["q"]:
        qs = buscar(qs, f["q"], CAMPOS_BUSQUEDA)
    return qs.order_by("vencimiento", "pk"), f, periodo, aviso


def _sumas(qs) -> list[dict]:
    """Total y saldo por moneda de las facturas del filtro, sin canceladas: un GROUP BY en la base con lo pagado en
    subconsulta (banco de carga 2026-10-31: antes traía todas las facturas y un IN con todos sus pagos)."""
    filas = (
        con_pagado(qs.exclude(estado=EstadoFactura.CANCELADA)).order_by().values("moneda")
        .annotate(suma_total=Sum("total"), suma_pagado=Sum("pagado"), n=Count("pk")).order_by("moneda")
    )  # fmt: skip
    return [
        {"moneda": f["moneda"], "total": f["suma_total"], "saldo": f["suma_total"] - f["suma_pagado"], "n": f["n"]}
        for f in filas
    ]


def _con_vencimiento(lista) -> list:
    hoy = timezone.localdate()
    for f in lista:
        f.dias_vencida = (hoy - f.vencimiento).days if f.saldo > 0 else 0
    return lista


@requiere("compras.ver")
def listado(request):
    qs, filtros, periodo, aviso = filtrar(request)
    pagina = paginar(request, qs, ajuste("COMPRAS_POR_PAGINA", 50))
    filas = _con_vencimiento(facturas_con_saldo(pagina.object_list))
    sumas = _sumas(qs)
    if quiere_json(request):
        return JsonResponse({
            "ok": True, "total": pagina.paginator.count, "pagina": pagina.number, "paginas": pagina.paginator.num_pages,
            "sumas": [{"moneda": s["moneda"], "total": f"{s['total']:.2f}", "saldo": f"{s['saldo']:.2f}",
                       "facturas": s["n"]} for s in sumas],
            "resultados": [
                {"id": f.pk, "numero": f.numero, "uuid": f.uuid, "proveedor": f.proveedor.nombre,
                 "fecha": f.fecha.isoformat(), "vencimiento": f.vencimiento.isoformat(), "estado": f.estado,
                 "moneda": f.moneda, "total": str(f.total), "pagado": str(f.pagado), "saldo": str(f.saldo),
                 "url": url_factura(f)}
                for f in filas
            ],
        })  # fmt: skip
    proveedor = None
    if filtros["proveedor"]:
        proveedor = permisos.visibles(request.user, Contacto).filter(pk=filtros["proveedor"]).first()
    sin_periodo = consulta_sin(request, {*CLAVES_PERIODO, "pagina"})
    contexto = {
        "pagina": pagina,
        "facturas": filas,
        "filtros": filtros,
        "estados": FILTRO_ESTADO,
        "periodo": periodo,
        "aviso_periodo": aviso,
        "sin_periodo": sin_periodo,
        "con_periodo": f"{sin_periodo}&periodo=este_mes" if sin_periodo else "periodo=este_mes",
        "consulta": consulta_sin(request, {"pagina"}),
        "sin_proveedor": consulta_sin(request, {"proveedor", "pagina"}),
        "sumas": sumas,
        "hay_filtros": bool(filtros["q"] or filtros["proveedor"]) or filtros["estado"] != "pendientes" or periodo,
        "proveedor_filtrado": proveedor,
        "url_antiguedad": url_antiguedad() if permisos.puede(request.user, "pagos.ver") else "",
        "puede_editar": permisos.puede(request.user, "compras.editar"),
    }
    plantilla = (
        "djangom/compras/_facturas.html"
        if request.headers.get("HX-Request") == "true"
        else "djangom/compras/facturas.html"
    )
    return render(request, plantilla, contexto)


@requiere("compras.ver")
def exportar(request):
    qs, filtros, periodo, _ = filtrar(request)
    columnas = [
        Columna("numero", "Factura"), Columna("uuid", "UUID", ancho=38), Columna("proveedor", "Proveedor", ancho=32),
        Columna("rfc", "RFC"), Columna("fecha", "Fecha", "fecha"), Columna("vence", "Vence", "fecha"),
        Columna("estado", "Estado"), Columna("moneda", "Moneda"), Columna("total", "Total", "dinero"),
        Columna("pagado", "Pagado", "dinero"), Columna("saldo", "Saldo", "dinero"),
    ]  # fmt: skip
    filas = [
        {"numero": f.numero, "uuid": f.uuid, "proveedor": f.proveedor.nombre, "rfc": f.rfc_emisor, "fecha": f.fecha,
         "vence": f.vencimiento, "estado": f.get_estado_display(), "moneda": f.moneda, "total": f.total,
         "pagado": f.pagado, "saldo": CERO if f.estado == EstadoFactura.CANCELADA else f.total - f.pagado}
        for f in con_pagado(qs).iterator(chunk_size=CHUNK_EXPORTE)
    ]  # fmt: skip
    elegidos = [("Búsqueda", filtros["q"]), ("Estado", FILTRO_ESTADO.get(filtros["estado"], "Todas"))]
    metadatos = Metadatos(por=nombre_de_usuario(request.user), filtros=[(k, v) for k, v in elegidos if v])
    tabla = Tabla("Cuentas por pagar", columnas, filas, periodo=periodo)
    return respuesta_excel(tabla, "Cuentas por pagar", metadatos=metadatos)


def _errores_al_form(form, error: ValidationError) -> None:
    if not hasattr(error, "error_dict"):
        form.add_error(None, error)
        return
    for campo, mensajes in error.message_dict.items():
        form.add_error(campo if campo in form.fields else None, mensajes)


def _en_base64(archivo, tope: int | None = None) -> str:
    """El archivo subido, en base64 para la entrada de la acción. Con `tope`, no se lee de más: el lector del CFDI
    rechaza lo que pase de su máximo con su propio mensaje."""
    archivo.seek(0)
    contenido = archivo.read() if tope is None else archivo.read(tope + 1)
    return base64.b64encode(contenido).decode("ascii")


def _entrada_factura(form) -> dict:
    datos = form.cleaned_data
    entrada = {**form.datos(), "ordenes": [o.pk for o in datos["ordenes"]]}
    if "proveedor" in entrada:
        entrada["proveedor"] = entrada["proveedor"].pk
    if datos.get("xml") is not None:
        entrada["xml_base64"] = _en_base64(datos["xml"], maximo_bytes())
        entrada["xml_nombre"] = datos["xml"].name or ""
    if datos.get("pdf") is not None:
        entrada["pdf_base64"] = _en_base64(datos["pdf"])
        entrada["pdf_nombre"] = datos["pdf"].name or "factura.pdf"
    return entrada


@requiere("compras.editar")
def nueva(request):
    """Alta de la factura: subiendo su XML (se llena sola) o capturándola. ?orden=<pk> la deja ligada a esa orden."""
    inicial = {"fecha": timezone.localdate()}
    orden_id = id_entero(request.GET.get("orden") or "")
    if orden_id:
        inicial["ordenes"] = [orden_id]
    form = FacturaForm(request.POST or None, request.FILES or None, initial=inicial, usuario=request.user)
    if request.method == "POST" and form.is_valid():
        try:
            factura = acciones.ejecutar("compras.registrar_factura", request.user, _entrada_factura(form)).valor
        except acciones.ErrorDeAccion as error:
            _errores_al_form(form, validacion_de(error))
        else:
            mensaje = f"Se registró la {factura.titulo.lower()}."
            if factura.avisos:
                mensaje += f" Revisa: {factura.avisos[0]}"
            return responder(request, url_factura(factura), mensaje, datos={"id": factura.pk, "avisos": factura.avisos})
    contexto = {"form": form}
    if request.method == "POST":
        primero = next((m for lista in form.errors.values() for m in lista), "Revisa los datos.")
        return responder(request, reverse("djangom_compras:facturas"), primero, ok=False, form=form,
                         plantilla="djangom/compras/factura_nueva.html", contexto=contexto)  # fmt: skip
    return render(request, "djangom/compras/factura_nueva.html", contexto)


@requiere("compras.ver")
def detalle(request, pk):
    from djangom.pagos.servicios import estado_de

    factura = permisos.obtener(request.user, FacturaProveedor.objects.select_related("proveedor", "creado_por"), pk=pk)
    estado = estado_de(factura)
    saldo = CERO if factura.estado == EstadoFactura.CANCELADA else estado.saldo
    puede_pagar = permisos.puede(request.user, "pagos.administrar") and factura.vigente and saldo > 0
    contexto = {
        "factura": factura,
        "pagado": estado.pagado,
        "saldo": saldo,
        "vencida": saldo > 0 and factura.vencimiento < timezone.localdate(),
        "ordenes": permisos.visibles(request.user, factura.ordenes.all()),
        "pagos": pagos_de([factura]),
        "conceptos": factura.cfdi.get("conceptos", []),
        "traslados_cfdi": factura.cfdi.get("traslados", []),
        "retenciones_cfdi": factura.cfdi.get("retenciones", []),
        "registros": historial(factura)[:HISTORIAL_MAX],
        "con_adjuntos": con_adjuntos("djangom_compras.facturaproveedor"),
        "puede_pagar": puede_pagar,
        "puede_cancelar": permisos.puede(request.user, "compras.editar") and factura.vigente and not estado.pagado,
        "form_pago": PagoForm(initial={"monto": saldo, "fecha": timezone.localdate(), "grupo": uuid.uuid4()}),
        "form_cancelar": MotivoForm(),
    }
    return render(request, "djangom/compras/factura.html", contexto)


@require_POST
@requiere("pagos.administrar")
def pagar(request, pk):
    factura = permisos.obtener(request.user, FacturaProveedor.objects.select_related("proveedor"), pk=pk)
    form = PagoForm(request.POST)
    if not form.is_valid():
        return responder(request, url_factura(factura), "Revisa los datos del pago.", ok=False, form=form)
    d = form.cleaned_data
    datos = {"id": factura.pk, **{c: d[c] for c in ("monto", "fecha", "forma_pago", "referencia", "notas", "grupo")}}
    try:
        filas = acciones.ejecutar("compras.pagar_factura", request.user, datos).valor
    except acciones.ErrorDeAccion as error:
        error = validacion_de(error)
        _errores_al_form(form, error)
        return responder(request, url_factura(factura), error.messages[0], ok=False, form=form)
    return responder(
        request, url_factura(factura), f"Se registró el pago {filas[0].folio}.", ancla="pagos",
        datos={"folio": filas[0].folio, "grupo": str(filas[0].grupo)},
    )  # fmt: skip


@require_POST
@requiere("compras.editar")
def cancelar(request, pk):
    factura = permisos.obtener(request.user, FacturaProveedor, pk=pk)
    form = MotivoForm(request.POST)
    if not form.is_valid():
        return responder(request, url_factura(factura), "Escribe el motivo de la cancelación.", ok=False, form=form)
    datos = {"id": factura.pk, "motivo": form.cleaned_data["motivo"]}
    try:
        factura = acciones.ejecutar("compras.cancelar_factura", request.user, datos).valor
    except acciones.ErrorDeAccion as error:
        return responder(request, url_factura(factura), validacion_de(error).messages[0], ok=False)
    return responder(request, url_factura(factura), f"Se canceló la {factura.titulo.lower()}.")
