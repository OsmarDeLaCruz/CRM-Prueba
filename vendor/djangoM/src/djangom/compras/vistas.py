"""Vistas de las órdenes de compra: listado (página, htmx y JSON), exportar, detalle, PDF, correo, acciones de estado y
la búsqueda de productos con su costo para la captura.

La captura y las recepciones viven en `vistas_captura`; las facturas del proveedor, en `vistas_facturas`. Permisos del
módulo «compras»: ver (listado, detalle, exportar, PDF) y editar (todo lo que escribe). Cada orden sale de
`permisos.obtener`: una ajena («solo mis compras») responde 404.

Toda escritura va por el ejecutor (`acciones.ejecutar("compras.…")`, ver acciones.py), el mismo camino que usa un
agente; un ErrorDeAccion se muestra con el mismo mensaje que antes daba el ValidationError del servicio (`validacion_de`).
"""

from decimal import Decimal
from urllib.parse import urlencode

from django.apps import apps
from django.contrib.auth import get_user_model
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db.models import CharField, Count, DecimalField, OuterRef, Subquery, Sum, Value
from django.db.models.functions import Cast, Coalesce
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST, require_safe

from djangom import acciones, permisos
from djangom.auditoria import historial
from djangom.catalogo.models import Producto
from djangom.catalogo.vistas import CAMPOS_BUSQUEDA as CAMPOS_PRODUCTO
from djangom.catalogo.vistas import LIMITE_BUSQUEDA
from djangom.conf import ajuste
from djangom.contactos.models import Contacto
from djangom.documentos.forms import CorreoForm, MotivoForm, nombre_de_usuario
from djangom.exportar import CHUNK_EXPORTE, Columna, DependenciaFaltante, Metadatos, Tabla, disposicion, respuesta_excel
from djangom.organizacion.activa import de_organizacion
from djangom.pagos.models import Direccion, Pago
from djangom.pagos.saldos import pagado_por_documento
from djangom.periodo import CLAVES_PERIODO, periodo_y_aviso
from djangom.permisos import requiere
from djangom.texto import buscar
from djangom.web.vistas import id_entero, paginar, quiere_json, responder

from . import documentos, facturas, inventario, servicios
from .models import Estado, EstadoFactura, EstadoRecepcion, FacturaProveedor, OrdenCompra

# Columnas ya normalizadas (texto.CampoBusqueda): folio de la orden y nombre, razón social, RFC y correo del proveedor.
CAMPOS_BUSQUEDA = ["busqueda", "proveedor__busqueda_fiscal"]
GRUPOS = {"abiertas": ("Abiertas", Estado.abiertas()), "por_recibir": ("Por recibir", Estado.por_recibir())}
FILTRO_ESTADO = {clave: texto for clave, (texto, _) in GRUPOS.items()} | dict(Estado.choices)
HISTORIAL_MAX = 100
CERO = Decimal("0")


def url_detalle(orden) -> str:
    return reverse("djangom_compras:detalle", args=[orden.pk])


def consulta_sin(request, claves) -> str:
    return urlencode([(k, v) for k, v in request.GET.items() if k not in claves and v])


def validacion_de(error: acciones.ErrorDeAccion) -> ValidationError:
    """El ValidationError que rechazó la acción, para repartirlo en el formulario como antes de pasar por el ejecutor;
    sin él (entrada inválida), uno con los mensajes del ejecutor."""
    if error.validacion is not None:
        return error.validacion
    if error.errores:
        por_campo: dict[str, list[str]] = {}
        for e in error.errores:
            por_campo.setdefault(e["campo"] or "__all__", []).append(e["mensaje"])
        return ValidationError(por_campo)
    return ValidationError(error.mensaje)


def filtrar(request):
    return filtrar_ordenes(request.user, request.GET)


def filtrar_ordenes(usuario, g):
    """(queryset, filtros, periodo, aviso) del listado según ?q=, estado, proveedor, comprador y periodo (sobre la
    fecha de la orden; sin periodo por defecto). Lo usa también compras.ordenes."""
    f = {
        "q": (g.get("q") or "").strip()[:120],
        "estado": g.get("estado") if g.get("estado") in FILTRO_ESTADO else "",
        "proveedor": id_entero(g.get("proveedor") or ""),
        "comprador": g.get("comprador") if g.get("comprador") == "yo" else id_entero(g.get("comprador") or ""),
    }
    periodo, aviso = periodo_y_aviso(g, timezone.localdate(), defecto=None)
    qs = de_organizacion(permisos.visibles(usuario, OrdenCompra)).select_related("proveedor", "comprador")
    if f["estado"] in GRUPOS:
        qs = qs.filter(estado__in=GRUPOS[f["estado"]][1])
    elif f["estado"]:
        qs = qs.filter(estado=f["estado"])
    if f["proveedor"]:
        qs = qs.filter(proveedor_id=f["proveedor"])
    if f["comprador"] == "yo":
        qs = qs.filter(comprador=usuario)
    elif f["comprador"]:
        qs = qs.filter(comprador_id=f["comprador"])
    if periodo is not None:
        qs = qs.filter(fecha__range=(periodo.desde, periodo.hasta))
    if f["q"]:
        qs = buscar(qs, f["q"], CAMPOS_BUSQUEDA)
    return qs.order_by("-fecha", "-pk"), f, periodo, aviso


def totales_del_filtro(qs, estado: str) -> list[dict]:
    """Suma del total por moneda, sin las canceladas salvo que el filtro sea justo «canceladas»."""
    if estado != Estado.CANCELADA:
        qs = qs.exclude(estado=Estado.CANCELADA)
    return list(qs.order_by().values("moneda").annotate(total=Sum("total"), n=Count("pk")).order_by("moneda"))


@requiere("compras.ver")
def listado(request):
    qs, filtros, periodo, aviso = filtrar(request)
    pagina = paginar(request, qs, ajuste("COMPRAS_POR_PAGINA", 50))
    totales = totales_del_filtro(qs, filtros["estado"])
    if quiere_json(request):
        return JsonResponse({
            "ok": True, "total": pagina.paginator.count, "pagina": pagina.number, "paginas": pagina.paginator.num_pages,
            "sumas": [{"moneda": t["moneda"], "total": f"{t['total']:.2f}", "ordenes": t["n"]} for t in totales],
            "resultados": [
                {"id": o.pk, "folio": o.folio, "fecha": o.fecha.isoformat(), "proveedor": o.proveedor.nombre,
                 "estado": o.estado, "moneda": o.moneda, "total": str(o.total), "url": url_detalle(o)}
                for o in pagina
            ],
        })  # fmt: skip
    proveedor = None
    if filtros["proveedor"]:
        proveedor = permisos.visibles(request.user, Contacto).filter(pk=filtros["proveedor"]).first()
    compradores = get_user_model().objects.filter(
        pk__in=permisos.visibles(request.user, OrdenCompra).values("comprador")
    )
    sin_periodo = consulta_sin(request, {*CLAVES_PERIODO, "pagina"})
    contexto = {
        "pagina": pagina,
        "ordenes": pagina.object_list,
        "filtros": filtros,
        "estados": FILTRO_ESTADO,
        "periodo": periodo,
        "aviso_periodo": aviso,
        "sin_periodo": sin_periodo,
        "con_periodo": f"{sin_periodo}&periodo=este_mes" if sin_periodo else "periodo=este_mes",
        "consulta": consulta_sin(request, {"pagina"}),
        "sin_proveedor": consulta_sin(request, {"proveedor", "pagina"}),
        "totales": totales,
        "hay_filtros": any(filtros.values()) or periodo is not None,
        "proveedor_filtrado": proveedor,
        "compradores": compradores.order_by("first_name", "username"),
        "puede_editar": permisos.puede(request.user, "compras.editar"),
    }
    plantilla = (
        "djangom/compras/_resultados.html"
        if request.headers.get("HX-Request") == "true"
        else "djangom/compras/listado.html"
    )
    return render(request, plantilla, contexto)


@requiere("compras.ver")
def exportar(request):
    qs, filtros, periodo, _ = filtrar(request)
    columnas = [
        Columna("folio", "Folio"), Columna("fecha", "Fecha", "fecha"), Columna("proveedor", "Proveedor", ancho=32),
        Columna("rfc", "RFC"), Columna("comprador", "Comprador", ancho=20), Columna("estado", "Estado"),
        Columna("esperada", "Se espera", "fecha"), Columna("moneda", "Moneda"),
        Columna("subtotal", "Subtotal", "dinero"), Columna("descuento", "Descuento", "dinero"),
        Columna("traslados", "Impuestos trasladados", "dinero"), Columna("retenciones", "Impuestos retenidos", "dinero"),
        Columna("total", "Total", "dinero"),
    ]  # fmt: skip
    filas = [
        {
            "folio": o.folio, "fecha": o.fecha, "proveedor": o.proveedor.nombre, "rfc": o.proveedor.rfc,
            "comprador": nombre_de_usuario(o.comprador) if o.comprador else "", "estado": o.get_estado_display(),
            "esperada": o.fecha_esperada, "moneda": o.moneda, "subtotal": o.subtotal, "descuento": o.descuento,
            "traslados": o.traslados, "retenciones": o.retenciones, "total": o.total,
        }
        for o in qs.iterator(chunk_size=CHUNK_EXPORTE)
    ]  # fmt: skip
    elegidos = [("Búsqueda", filtros["q"]), ("Estado", FILTRO_ESTADO.get(filtros["estado"], ""))]
    metadatos = Metadatos(por=nombre_de_usuario(request.user), filtros=[(k, v) for k, v in elegidos if v])
    return respuesta_excel(Tabla("Compras", columnas, filas, periodo=periodo), "Compras", metadatos=metadatos)


def linea_de_tiempo(orden) -> list[dict]:
    recibida = "Recibida en parte" if orden.estado == Estado.RECIBIDA_PARCIAL else "Recibida"
    pasos = [
        ("Borrador", orden.creado, True),
        ("Enviada", orden.enviada_el, orden.enviada_el is not None),
        (recibida, orden.recibida_el, orden.estado in (Estado.RECIBIDA, Estado.RECIBIDA_PARCIAL)),
    ]
    if orden.estado == Estado.CANCELADA:
        pasos.append(("Cancelada", orden.cancelada_el, True))
    hechos = [i for i, (_, _, hecho) in enumerate(pasos) if hecho]
    actual = hechos[-1] if hechos else 0
    return [{"texto": t, "fecha": f, "hecho": h, "actual": i == actual} for i, (t, f, h) in enumerate(pasos)]


def con_adjuntos(etiqueta: str) -> bool:
    if not apps.is_installed("djangom.adjuntos"):
        return False
    return etiqueta in {m.lower() for m in ajuste("ADJUNTOS_MODELOS", ())}


def facturas_con_saldo(qs) -> list:
    """Las facturas con `pagado` y `saldo` (de djangom.pagos, en una consulta) para pintarlas."""
    lista = list(qs)
    pagado = pagado_por_documento(facturas.fuente(), [f.pk for f in lista])
    for f in lista:
        f.pagado = pagado.get(str(f.pk), CERO)
        f.saldo = CERO if f.estado == EstadoFactura.CANCELADA else f.total - f.pagado
    return lista


def con_pagado(qs):
    """Las facturas de `qs` con `pagado` anotado: Σ de sus filas de djangom.pagos (las mismas que suma
    `saldos.pagado_por_documento`) en una subconsulta por factura, para sumar o exportar sin traer a Python todas las
    facturas ni un IN con todos sus pk (banco de carga 2026-10-31)."""
    tipo = ContentType.objects.get_for_model(FacturaProveedor)
    pagos = (
        Pago.objects.filter(
            documento_tipo=tipo, direccion=Direccion.PAGO, documento_id=Cast(OuterRef("pk"), CharField())
        )
        .order_by().values("documento_id").annotate(suma=Sum("monto")).values("suma")
    )  # fmt: skip
    dinero = DecimalField(max_digits=14, decimal_places=2)
    return qs.annotate(pagado=Coalesce(Subquery(pagos, output_field=dinero), Value(CERO), output_field=dinero))


def pagos_de(lista_facturas) -> list:
    """Las filas de djangom.pagos de esas facturas, de la más vieja a la más nueva."""
    if not lista_facturas:
        return []
    tipo = ContentType.objects.get_for_model(FacturaProveedor)
    return list(
        Pago.objects.filter(documento_tipo=tipo, documento_id__in=[str(f.pk) for f in lista_facturas])
        .select_related("revierte").order_by("fecha", "pk")
    )  # fmt: skip


def acciones_de(usuario, orden, con_partidas: bool) -> dict:
    """Qué botones lleva el detalle (y qué devuelve compras.orden en `acciones`)."""
    puede_editar = permisos.puede(usuario, "compras.editar")
    abierta = orden.estado != Estado.CANCELADA
    return {
        "editar": puede_editar and orden.editable,
        "enviar": puede_editar and orden.estado == Estado.BORRADOR,
        "reabrir": puede_editar and orden.estado == Estado.ENVIADA and not orden.recepciones.exists(),
        "recibir": puede_editar and orden.estado in Estado.por_recibir(),
        "facturar": puede_editar and orden.estado in Estado.comprometidas(),
        "cancelar": puede_editar and abierta and orden.estado != Estado.RECIBIDA,
        "revertir": puede_editar and abierta,
        "correo": puede_editar and abierta and con_partidas,
    }


@requiere("compras.ver")
def detalle(request, pk):
    orden = permisos.obtener(request.user, OrdenCompra.objects.select_related("proveedor", "comprador"), pk=pk)
    partidas = list(orden.partidas.select_related("producto"))
    recibido = servicios.recibido_por_partida(orden)
    for p in partidas:
        p.recibido = recibido.get(p.pk, CERO)
        p.pendiente = p.cantidad - p.recibido
    lista_facturas = facturas_con_saldo(orden.facturas.select_related("proveedor").order_by("fecha", "pk"))
    vigentes = orden.recepciones.filter(estado=EstadoRecepcion.REGISTRADA).count()
    contexto = {
        "orden": orden,
        "partidas": partidas,
        "desglose": documentos.desglose(servicios.calculo(partidas, orden.moneda)),
        "con_letra": documentos.importe_con_letra(orden.total, orden.moneda),
        "proveedor": documentos.datos_del_proveedor(orden),
        "almacen": inventario.nombre_almacen(orden.almacen_id),
        "pasos": linea_de_tiempo(orden),
        "recepciones": orden.recepciones.prefetch_related("partidas__partida").select_related("creado_por"),
        "facturas": lista_facturas,
        "pagos": pagos_de(lista_facturas),
        "registros": historial(orden)[:HISTORIAL_MAX],
        "con_recepciones": orden.estado not in (Estado.BORRADOR,) or orden.recepciones.exists(),
        "con_descuento": any(p.descuento_porcentaje for p in partidas),
        "con_actividades": apps.is_installed("djangom.actividades"),
        "con_adjuntos": con_adjuntos("djangom_compras.ordencompra"),
        "acciones": acciones_de(request.user, orden, bool(partidas)),
        "form_cancelar": MotivoForm(),
        "form_revertir": MotivoForm(prefix="revertir"),
        "form_correo": CorreoForm(
            initial={
                "para": documentos.datos_del_proveedor(orden).get("correo", ""),
                "asunto": _asunto(orden),
                "mensaje": documentos.mensaje_por_defecto(orden),
            }
        ),  # fmt: skip
        "recepciones_vigentes": vigentes,
        "con_inventario": inventario.activo(),
    }
    return render(request, "djangom/compras/detalle.html", contexto)


def _asunto(orden) -> str:
    emisor = ajuste("VENTAS_EMISOR", {}).get("nombre", "")
    return f"{orden.titulo}{f' · {emisor}' if emisor else ''}"


def _accion(request, pk, nombre, mensaje, **datos):
    orden = permisos.obtener(request.user, OrdenCompra, pk=pk)
    try:
        orden = acciones.ejecutar(nombre, request.user, {"id": orden.pk, **datos}).valor
    except acciones.ErrorDeAccion as error:
        return responder(request, url_detalle(orden), validacion_de(error).messages[0], ok=False)
    return responder(request, url_detalle(orden), mensaje(orden), datos={"estado": orden.estado})


@require_POST
@requiere("compras.editar")
def enviar(request, pk):
    return _accion(request, pk, "compras.enviar", lambda o: f"{o.titulo} quedó enviada.")


@require_POST
@requiere("compras.editar")
def reabrir(request, pk):
    return _accion(request, pk, "compras.reabrir", lambda o: f"{o.titulo} volvió a borrador.")


@require_POST
@requiere("compras.editar")
def cancelar(request, pk):
    form = MotivoForm(request.POST)
    orden = permisos.obtener(request.user, OrdenCompra, pk=pk)
    if not form.is_valid():
        return responder(request, url_detalle(orden), "Escribe el motivo de la cancelación.", ok=False, form=form)
    return _accion(
        request, pk, "compras.cancelar", lambda o: f"Se canceló {o.titulo}.", motivo=form.cleaned_data["motivo"]
    )


@require_safe
@requiere("compras.ver")
def pdf(request, pk):
    """El PDF en el navegador (?descargar=1 lo baja). ?html=1 da el HTML del PDF, para revisarlo sin WeasyPrint."""
    orden = permisos.obtener(request.user, OrdenCompra.objects.select_related("proveedor", "comprador"), pk=pk)
    if request.GET.get("html"):
        return HttpResponse(documentos.html_de(orden))
    try:
        contenido = documentos.pdf_de(orden)
    except DependenciaFaltante as error:
        return responder(request, url_detalle(orden), str(error), ok=False)
    respuesta = HttpResponse(contenido, content_type="application/pdf")
    respuesta["Content-Disposition"] = disposicion(
        documentos.nombre_pdf(orden), adjunto=bool(request.GET.get("descargar"))
    )
    return respuesta


@require_POST
@requiere("compras.editar")
def correo(request, pk):
    orden = permisos.obtener(request.user, OrdenCompra, pk=pk)
    form = CorreoForm(request.POST)
    if not form.is_valid():
        return responder(request, url_detalle(orden), "Revisa los datos del correo.", ok=False, form=form)
    datos = {c: form.cleaned_data[c] for c in ("para", "copia", "asunto", "mensaje")}
    try:
        hecho = acciones.ejecutar("compras.enviar_correo", request.user, {"id": orden.pk, **datos})
    except acciones.ErrorDeAccion as error:
        if isinstance(error.original, DependenciaFaltante):
            return responder(request, url_detalle(orden), str(error.original), ok=False)
        error = validacion_de(error)
        if hasattr(error, "error_dict"):
            for campo, mensajes in error.message_dict.items():
                form.add_error(campo if campo in form.fields else None, mensajes)
            return responder(request, url_detalle(orden), error.messages[0], ok=False, form=form)
        return responder(request, url_detalle(orden), error.messages[0], ok=False)
    if "aviso" in hecho.valor:  # salió el correo pero no quedó enviada (consejo 2026-10-31)
        return responder(request, url_detalle(orden), hecho.valor["aviso"], ok=False)
    enviados = hecho.valor["enviados"]
    return responder(request, url_detalle(orden), f"Se envió a {', '.join(enviados)}.")


def _texto(valor) -> str | None:
    return None if valor is None else f"{valor}"


@requiere("compras.editar")
def buscar_producto(request):
    """`?q=` → el JSON de `djangom_catalogo:buscar` con el costo de referencia como `precio`: lo que la captura
    (documentos/captura.js) propone al elegir el producto. Solo productos activos; el código exacto va primero."""
    consulta = (request.GET.get("q") or "").strip()[:120]
    if not consulta:
        return JsonResponse({"resultados": []})
    resultados, mas = productos_con_costo(consulta)
    return JsonResponse({"resultados": resultados, "mas": mas})


def productos_con_costo(consulta: str) -> tuple[list[dict], bool]:
    """(productos activos que empatan, ¿hay más?), con el costo como `precio`. Lo usa también compras.buscar_producto."""
    qs = buscar(Producto.objects.filter(activo=True), consulta, CAMPOS_PRODUCTO).order_by("codigo")
    encontrados = list(qs[: LIMITE_BUSQUEDA + 1])
    exacto = Producto.objects.filter(activo=True, codigo__iexact=consulta).first()
    if exacto is not None:
        encontrados = [exacto, *(p for p in encontrados if p.pk != exacto.pk)]
    resultados = [
        {
            "id": p.pk, "codigo": p.codigo, "nombre": p.nombre, "tipo": p.tipo, "unidad": p.unidad,
            "unidad_texto": p.unidad_legible, "clave_prod_serv": p.clave_prod_serv, "precio": _texto(p.costo),
            "sin_precio": p.costo is None, "moneda": "MXN", "costo": _texto(p.costo),
            "inventariable": p.inventariable, "impuestos": {k: _texto(v) for k, v in p.config_impuestos().items()},
        }
        for p in encontrados[:LIMITE_BUSQUEDA]
    ]  # fmt: skip
    return resultados, len(encontrados) > LIMITE_BUSQUEDA
