"""Vistas de ventas: listado (página, htmx y JSON), exportar, detalle, PDF, correo y las acciones de estado.

Toda escritura va por el ejecutor (`acciones.ejecutar("ventas.…")`, ver acciones.py), el mismo camino de un agente; el
error de la acción se rehace como el ValidationError del servicio (`validacion_de`) y la pantalla responde igual.

La captura (alta, edición, recálculo) y las entregas viven en `vistas_captura`. Permisos del módulo «ventas»: ver
(listado, detalle, exportar, PDF) y editar (todo lo que escribe). Cada venta sale de `permisos.obtener`: una ajena
(«solo mis ventas») responde 404.
"""

from urllib.parse import urlencode

from django.apps import apps
from django.contrib.auth import get_user_model
from django.core.exceptions import NON_FIELD_ERRORS, ValidationError
from django.db.models import Count, Sum
from django.http import Http404, HttpResponse, JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST, require_safe

from djangom import acciones, permisos
from djangom.auditoria import historial
from djangom.conf import ajuste
from djangom.contactos.models import Contacto
from djangom.documentos.forms import CorreoForm, MotivoForm, nombre_de_usuario
from djangom.exportar import CHUNK_EXPORTE, Columna, DependenciaFaltante, Metadatos, Tabla, disposicion, respuesta_excel
from djangom.organizacion.activa import de_organizacion
from djangom.periodo import CLAVES_PERIODO, periodo_y_aviso
from djangom.permisos import requiere
from djangom.texto import buscar
from djangom.web.vistas import id_entero, paginar, quiere_json, responder

from . import documentos, inventario, secciones, servicios
from .models import Estado, EstadoEntrega, Venta

# Columnas ya normalizadas (texto.CampoBusqueda): folios de la venta y nombre, razón social, RFC y correo del cliente.
CAMPOS_BUSQUEDA = ["busqueda", "cliente__busqueda_fiscal"]
GRUPOS = {"abiertas": ("Abiertas", Estado.abiertas()), "cotizaciones": ("Cotizaciones", Estado.cotizaciones()),
          "pedidos": ("Pedidos", Estado.pedidos())}  # fmt: skip
FILTRO_ESTADO = {clave: texto for clave, (texto, _) in GRUPOS.items()} | dict(Estado.choices)
HISTORIAL_MAX = 100


def url_detalle(venta) -> str:
    return reverse("djangom_ventas:detalle", args=[venta.pk])


def _consulta_sin(request, claves) -> str:
    return urlencode([(k, v) for k, v in request.GET.items() if k not in claves and v])


def filtrar(request):
    """(queryset, filtros, periodo, aviso del periodo) del listado según ?q=, estado, cliente, vendedor y periodo."""
    return consulta(request.user, request.GET, secciones.filtros_de(request), request)


def consulta(usuario, g, extras=None, request=None):
    """Lo de `filtrar` con los parámetros en un dict: la usa también ventas.listado. Los filtros extra de otros
    módulos piden el request, así que sin él no aplican."""
    f = {
        "q": (g.get("q") or "").strip()[:120],
        "estado": g.get("estado") if g.get("estado") in FILTRO_ESTADO else "",
        "cliente": id_entero(g.get("cliente") or ""),
        "vendedor": g.get("vendedor") if g.get("vendedor") == "yo" else id_entero(g.get("vendedor") or ""),
    }
    extras = extras or {}
    f["extra"] = g.get("extra") if g.get("extra") in extras else ""
    periodo, aviso = periodo_y_aviso(g, timezone.localdate(), defecto=None)
    qs = de_organizacion(permisos.visibles(usuario, Venta)).select_related("cliente", "vendedor")
    if f["estado"] in GRUPOS:
        qs = qs.filter(estado__in=GRUPOS[f["estado"]][1])
    elif f["estado"]:
        qs = qs.filter(estado=f["estado"])
    if f["cliente"]:
        qs = qs.filter(cliente_id=f["cliente"])
    if f["vendedor"] == "yo":
        qs = qs.filter(vendedor=usuario)
    elif f["vendedor"]:
        qs = qs.filter(vendedor_id=f["vendedor"])
    if periodo is not None:
        qs = qs.filter(fecha__range=(periodo.desde, periodo.hasta))
    if f["q"]:
        qs = buscar(qs, f["q"], CAMPOS_BUSQUEDA)
    if f["extra"]:
        qs = extras[f["extra"]].aplicar(request, qs)
    return qs.order_by("-fecha", "-pk"), f, periodo, aviso


def totales_del_filtro(qs, estado: str) -> list[dict]:
    """Suma del total por moneda. Sin las canceladas, salvo que el filtro sea justo «canceladas» (Creativo H155 y N35:
    decía «$0.00 sin contar cancelados» junto a renglones con total)."""
    if estado != Estado.CANCELADA:
        qs = qs.exclude(estado=Estado.CANCELADA)
    filas = qs.order_by().values("moneda").annotate(total=Sum("total"), n=Count("pk")).order_by("moneda")
    return list(filas)


@requiere("ventas.ver")
def listado(request):
    qs, filtros, periodo, aviso = filtrar(request)
    pagina = paginar(request, qs, ajuste("VENTAS_POR_PAGINA", 50))
    totales = totales_del_filtro(qs, filtros["estado"])
    if quiere_json(request):
        return JsonResponse({
            "ok": True, "total": pagina.paginator.count, "pagina": pagina.number, "paginas": pagina.paginator.num_pages,
            "sumas": [{"moneda": t["moneda"], "total": f"{t['total']:.2f}", "ventas": t["n"]} for t in totales],
            "resultados": [
                {
                    "id": v.pk, "folio": v.folio, "folio_pedido": v.folio_pedido, "fecha": v.fecha.isoformat(),
                    "cliente": v.cliente.nombre, "estado": v.estado, "moneda": v.moneda, "total": str(v.total),
                    "url": url_detalle(v),
                }
                for v in pagina
            ],
        })  # fmt: skip
    vendedores = get_user_model().objects.filter(pk__in=permisos.visibles(request.user, Venta).values("vendedor"))
    cliente = None
    if filtros["cliente"]:
        cliente = permisos.visibles(request.user, Contacto).filter(pk=filtros["cliente"]).first()
    sin_periodo = _consulta_sin(request, {*CLAVES_PERIODO, "pagina"})
    contexto = {
        "pagina": pagina,
        "ventas": pagina.object_list,
        "filtros": filtros,
        "estados": FILTRO_ESTADO,
        "filtros_extra": secciones.filtros_de(request).values(),
        "periodo": periodo,
        "aviso_periodo": aviso,
        "sin_periodo": sin_periodo,
        "con_periodo": f"{sin_periodo}&periodo=este_mes" if sin_periodo else "periodo=este_mes",
        "consulta": _consulta_sin(request, {"pagina"}),
        "sin_cliente": _consulta_sin(request, {"cliente", "pagina"}),
        "totales": totales,
        "hay_filtros": any(filtros.values()) or periodo is not None,
        "cliente_filtrado": cliente,
        "vendedores": vendedores.order_by("first_name", "username"),
        "puede_editar": permisos.puede(request.user, "ventas.editar"),
    }
    plantilla = (
        "djangom/ventas/_resultados.html"
        if request.headers.get("HX-Request") == "true"
        else "djangom/ventas/listado.html"
    )
    return render(request, plantilla, contexto)


@requiere("ventas.ver")
def exportar(request):
    qs, filtros, periodo, _ = filtrar(request)
    columnas = [
        Columna("folio", "Cotización"), Columna("folio_pedido", "Pedido"), Columna("fecha", "Fecha", "fecha"),
        Columna("cliente", "Cliente", ancho=32), Columna("rfc", "RFC"), Columna("vendedor", "Vendedor", ancho=20),
        Columna("estado", "Estado"), Columna("moneda", "Moneda"), Columna("subtotal", "Subtotal", "dinero"),
        Columna("descuento", "Descuento", "dinero"), Columna("traslados", "Impuestos trasladados", "dinero"),
        Columna("retenciones", "Impuestos retenidos", "dinero"), Columna("total", "Total", "dinero"),
    ]  # fmt: skip
    filas = [
        {
            "folio": v.folio, "folio_pedido": v.folio_pedido, "fecha": v.fecha, "cliente": v.cliente.nombre,
            "rfc": v.cliente.rfc, "vendedor": nombre_de_usuario(v.vendedor) if v.vendedor else "",
            "estado": v.get_estado_display(), "moneda": v.moneda, "subtotal": v.subtotal, "descuento": v.descuento,
            "traslados": v.traslados, "retenciones": v.retenciones, "total": v.total,
        }
        for v in qs.iterator(chunk_size=CHUNK_EXPORTE)
    ]  # fmt: skip
    elegidos = [("Búsqueda", filtros["q"]), ("Estado", FILTRO_ESTADO.get(filtros["estado"], ""))]
    metadatos = Metadatos(por=nombre_de_usuario(request.user), filtros=[(k, v) for k, v in elegidos if v])
    return respuesta_excel(Tabla("Ventas", columnas, filas, periodo=periodo), "Ventas", metadatos=metadatos)


def linea_de_tiempo(venta) -> list[dict]:
    """Los pasos de la venta con su fecha: hecho, el actual o por venir. Cancelada agrega su paso al final."""
    entrega = "Entregada en parte" if venta.estado == Estado.ENTREGA_PARCIAL else "Entregada"
    pasos = [
        ("Cotización", venta.creado, True),
        ("Enviada", venta.enviada_el, venta.enviada_el is not None),
        ("Pedido", venta.aceptada_el, venta.aceptada_el is not None),
        (entrega, venta.entregada_el, venta.estado in (Estado.ENTREGADA, Estado.ENTREGA_PARCIAL)),
    ]
    if venta.estado == Estado.CANCELADA:
        pasos.append(("Cancelada", venta.cancelada_el, True))
    if venta.estado == Estado.REEMPLAZADA:
        pasos.append(("Reemplazada", None, True))
    hechos = [i for i, (_, _, hecho) in enumerate(pasos) if hecho]
    actual = hechos[-1] if hechos else 0
    return [{"texto": t, "fecha": f, "hecho": h, "actual": i == actual} for i, (t, f, h) in enumerate(pasos)]


def disponibles(venta, puede_editar: bool, hay_partidas: bool) -> dict[str, bool]:
    """Qué botones del detalle aplican a la venta para este usuario; ventas.detalle devuelve lo mismo."""
    abierta = venta.estado not in (Estado.CANCELADA, Estado.REEMPLAZADA)
    return {
        "editar": puede_editar and venta.editable,
        "enviar": puede_editar and venta.estado == Estado.BORRADOR,
        "reabrir": puede_editar and venta.estado == Estado.ENVIADA,
        "aceptar": puede_editar and venta.estado in (Estado.BORRADOR, Estado.ENVIADA),
        "entregar": puede_editar and venta.estado in (Estado.ACEPTADA, Estado.ENTREGA_PARCIAL),
        "cancelar": puede_editar and abierta and venta.estado != Estado.ENTREGADA,
        "revertir": puede_editar and abierta,
        "correo": puede_editar and abierta and hay_partidas,
        "duplicar": puede_editar,
        "nueva_version": puede_editar and venta.puede_pasar_a(Estado.REEMPLAZADA),
    }


def _con_adjuntos() -> bool:
    if not apps.is_installed("djangom.adjuntos"):
        return False
    return "djangom_ventas.venta" in {m.lower() for m in ajuste("ADJUNTOS_MODELOS", ())}


@requiere("ventas.ver")
def detalle(request, pk):
    venta = permisos.obtener(
        request.user, Venta.objects.select_related("cliente", "vendedor", "lista", "direccion_entrega"), pk=pk
    )
    partidas = list(venta.partidas.select_related("producto"))
    entregado = servicios.entregado_por_partida(venta)
    faltan = servicios.pendientes(venta)
    for p in partidas:
        p.entregado = entregado.get(p.pk, 0)
        p.pendiente = faltan.get(p.pk, 0)
    puede_editar = permisos.puede(request.user, "ventas.editar")
    contexto = {
        "venta": venta,
        "partidas": partidas,
        "desglose": documentos.desglose(servicios.calculo(partidas, venta.moneda, venta=venta)),
        "con_letra": documentos.importe_con_letra(venta.total, venta.moneda),
        "cliente": documentos.datos_del_cliente(venta),
        "entrega": documentos.entrega_de(venta),
        "pasos": linea_de_tiempo(venta),
        "entregas": venta.entregas.prefetch_related("partidas__partida").select_related("creado_por"),
        "registros": historial(venta)[:HISTORIAL_MAX],
        "con_entregas": venta.es_pedido,
        "con_descuento": any(p.descuento_porcentaje for p in partidas),
        "con_actividades": apps.is_installed("djangom.actividades"),
        "con_adjuntos": _con_adjuntos(),
        "puede_editar": puede_editar,
        "acciones": disponibles(venta, puede_editar, bool(partidas)),
        "form_cancelar": MotivoForm(),
        "form_revertir": MotivoForm(prefix="revertir"),
        "form_correo": CorreoForm(
            initial={
                "para": documentos.datos_del_cliente(venta).get("correo", ""),
                "asunto": documentos.asunto_por_defecto(venta),
                "mensaje": documentos.mensaje_por_defecto(venta),
            }
        ),  # fmt: skip
        "entregas_vigentes": venta.entregas.filter(estado=EstadoEntrega.REGISTRADA).count(),
        "con_inventario": inventario.activo(),
        "secciones": secciones.pintar_secciones(request, venta),
    }
    return render(request, "djangom/ventas/detalle.html", contexto)


def validacion_de(error: acciones.ErrorDeAccion) -> ValidationError:
    """El ValidationError que daba el servicio, rehecho desde la acción rechazada (por campo si lo era), para que la
    pantalla lo pinte igual que antes. Lo ajeno o desaparecido sigue siendo 404."""
    if isinstance(error, acciones.NoEncontrado):
        raise Http404(error.mensaje)
    if not any(e["campo"] for e in error.errores):
        return ValidationError([e["mensaje"] for e in error.errores] or [error.mensaje])
    por_campo: dict[str, list[str]] = {}
    for e in error.errores:
        por_campo.setdefault(e["campo"] or NON_FIELD_ERRORS, []).append(e["mensaje"])
    return ValidationError(por_campo)


def _accion(request, pk, nombre, mensaje, **datos):
    venta = permisos.obtener(request.user, Venta, pk=pk)
    try:
        venta = acciones.ejecutar(nombre, request.user, {"id": venta.pk, **datos}).valor
    except acciones.ErrorDeAccion as error:
        return responder(request, url_detalle(venta), validacion_de(error).messages[0], ok=False)
    return responder(request, url_detalle(venta), mensaje(venta), datos={"estado": venta.estado})


@require_POST
@requiere("ventas.editar")
def enviar(request, pk):
    return _accion(request, pk, "ventas.enviar", lambda v: f"{v.titulo} quedó enviada.")


@require_POST
@requiere("ventas.editar")
def reabrir(request, pk):
    return _accion(request, pk, "ventas.reabrir", lambda v: f"{v.titulo} volvió a borrador.")


@require_POST
@requiere("ventas.editar")
def aceptar(request, pk):
    return _accion(request, pk, "ventas.aceptar", lambda v: f"Se aceptó: es el pedido {v.folio_pedido}.")


@require_POST
@requiere("ventas.editar")
def cancelar(request, pk):
    form = MotivoForm(request.POST)
    venta = permisos.obtener(request.user, Venta, pk=pk)
    if not form.is_valid():
        return responder(request, url_detalle(venta), "Escribe el motivo de la cancelación.", ok=False, form=form)
    return _accion(
        request, pk, "ventas.cancelar", lambda v: f"Se canceló {v.titulo}.", motivo=form.cleaned_data["motivo"]
    )


@require_POST
@requiere("ventas.editar")
def duplicar(request, pk):
    venta = permisos.obtener(request.user, Venta, pk=pk)
    try:
        copia = acciones.ejecutar("ventas.duplicar", request.user, {"id": venta.pk}).valor
    except acciones.ErrorDeAccion as error:
        return responder(request, url_detalle(venta), validacion_de(error).messages[0], ok=False)
    destino = reverse("djangom_ventas:editar", args=[copia.pk])
    return responder(
        request, destino, f"Se copió en la cotización {copia.folio}.", datos={"id": copia.pk, "url": destino}
    )


@require_POST
@requiere("ventas.editar")
def nueva_version(request, pk):
    venta = permisos.obtener(request.user, Venta, pk=pk)
    try:
        nueva = acciones.ejecutar("ventas.nueva_version", request.user, {"id": venta.pk}).valor
    except acciones.ErrorDeAccion as error:
        return responder(request, url_detalle(venta), validacion_de(error).messages[0], ok=False)
    destino = reverse("djangom_ventas:editar", args=[nueva.pk])
    return responder(request, destino, f"Se abrió la versión {nueva.folio}.", datos={"id": nueva.pk, "url": destino})


@require_safe
@requiere("ventas.ver")
def pdf(request, pk):
    """El PDF en el navegador (?descargar=1 lo baja). ?html=1 da el HTML del PDF, para revisarlo sin WeasyPrint."""
    venta = permisos.obtener(
        request.user, Venta.objects.select_related("cliente", "vendedor", "direccion_entrega"), pk=pk
    )
    if request.GET.get("html"):
        return HttpResponse(documentos.html_de(venta))
    try:
        contenido = documentos.pdf_de(venta)
    except DependenciaFaltante as error:
        return responder(request, url_detalle(venta), str(error), ok=False)
    respuesta = HttpResponse(contenido, content_type="application/pdf")
    respuesta["Content-Disposition"] = disposicion(
        documentos.nombre_pdf(venta), adjunto=bool(request.GET.get("descargar"))
    )
    return respuesta


@require_POST
@requiere("ventas.editar")
def correo(request, pk):
    venta = permisos.obtener(request.user, Venta, pk=pk)
    form = CorreoForm(request.POST)
    if not form.is_valid():
        return responder(request, url_detalle(venta), "Revisa los datos del correo.", ok=False, form=form)
    datos = {campo: form.cleaned_data[campo] for campo in ("para", "asunto", "mensaje", "copia")}
    try:
        valor = acciones.ejecutar("ventas.enviar_correo", request.user, {"id": venta.pk, **datos}).valor
    except acciones.ErrorDeAccion as error:
        error = validacion_de(error)
        if hasattr(error, "error_dict"):
            for campo, mensajes in error.message_dict.items():
                form.add_error(campo if campo in form.fields else None, mensajes)
            return responder(request, url_detalle(venta), error.messages[0], ok=False, form=form)
        return responder(request, url_detalle(venta), error.messages[0], ok=False)
    if "aviso" in valor:  # salió el correo pero no quedó enviada (consejo 2026-10-31)
        return responder(request, url_detalle(venta), valor["aviso"], ok=False)
    return responder(request, url_detalle(venta), f"Se envió a {', '.join(valor['enviados'])}.")
