"""Órdenes de compra: listado con filtros y Excel (la lista o el backlog por recibir), detalle con doble firma,
envío, cancelación y PDF.

La orden es de djangom.compras con su `FichaOrdenCompra` (razón social, firmas, para quién). Solo se listan las que
tienen ficha. Ver pide «ordenes_compra.ver»; autorizar, la bandera «autorizar_compra» o ser autorizador; enviar y
cancelar, «autorizar_compra»; recibir, «recibir_compra»; editar, «crear» en órdenes de compra.
"""

from decimal import Decimal

from django.core.exceptions import ValidationError
from django.http import Http404, HttpResponse
from django.shortcuts import render
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST, require_safe
from djangom.auditoria import historial
from djangom.compras import documentos
from djangom.compras import servicios as compras
from djangom.compras.models import Estado, OrdenCompra
from djangom.documentos.letras import importe_con_letra
from djangom.documentos.pdf import desglose
from djangom.exportar import Columna, DependenciaFaltante, Metadatos, Tabla, disposicion, html_a_pdf, respuesta_excel
from djangom.periodo import CLAVES_PERIODO, periodo_y_aviso
from djangom.permisos import requiere
from djangom.texto import buscar
from djangom.web.vistas import id_entero, paginar, responder

from nucleo import roles
from nucleo.alcance import ordenes_visibles, sin_campos, solicitudes_visibles, ve_costos_de_compra
from nucleo.empresa import filtrar_por_empresa
from operacion.fichas import siguiente_unica

from . import fichas, servicios
from .chips import FiltrosOrdenes
from .forms_compras import MotivoForm, proveedores
from .models import Autorizador, SolicitudCompra

AUTORIZADA = "autorizada"
CENTAVO = Decimal("0.01")
# Lo que dice la bitácora de una orden sobre lo que se paga al proveedor.
CAMPOS_DE_COSTO = {"total", "referencia_cotizacion_proveedor", "link_cotizacion_proveedor"}
ESTADOS = [("borrador", "Borrador"), (AUTORIZADA, "Autorizada"), ("enviada", "Enviada al proveedor"),
           ("recibida_parcial", "Recibida en parte"), ("recibida", "Recibida"), ("cancelada", "Cancelada")]  # fmt: skip
NOMBRE_ESTADO = dict(ESTADOS)
TONOS = {"borrador": "neutro", AUTORIZADA: "activo", "enviada": "activo", "recibida_parcial": "aviso",
         "recibida": "bien", "cancelada": "neutro"}  # fmt: skip
CAMPOS_BUSQUEDA = ["folio", "proveedor__nombre", "proveedor__rfc", "coebsa__para_cliente__nombre",
                   "coebsa__orden_trabajo__folio"]  # fmt: skip


def estado_de(orden) -> str:
    """El estado que ve COEBSA: un borrador ya autorizado se muestra «Autorizada»."""
    if orden.estado == Estado.BORRADOR and orden.coebsa.autorizada:
        return AUTORIZADA
    return orden.estado


def firmas_de(ficha) -> str:
    if ficha.autorizada:
        return "Autorizada"
    return "Primera firma" if ficha.primera_firma_id else "Sin autorizar"


def para_de(ficha) -> str:
    if ficha.para_cliente_id:
        return ficha.para_cliente.nombre
    if ficha.orden_trabajo_id:
        return f"OT {ficha.orden_trabajo.folio}"
    return "Inventario"


def _base(request):
    qs = OrdenCompra.objects.filter(coebsa__isnull=False).select_related(
        "proveedor", "coebsa__razon_social", "coebsa__para_cliente", "coebsa__orden_trabajo"
    )
    return filtrar_por_empresa(ordenes_visibles(request.user, qs), request, "coebsa__razon_social")


def filtrar(request, g=None):
    """(consulta, filtros, periodo, aviso) de la lista; `g` es request.GET o la consulta de una vista guardada."""
    g = request.GET if g is None else g
    f = {
        "q": (g.get("q") or "").strip()[:120],
        "estado": g.get("estado") if g.get("estado") in NOMBRE_ESTADO else "",
        "proveedor": id_entero(g.get("proveedor") or ""),
    }
    periodo, aviso = periodo_y_aviso(g, timezone.localdate(), defecto=None)
    qs = _base(request)
    if f["estado"] == AUTORIZADA:
        qs = qs.filter(estado=Estado.BORRADOR, coebsa__autorizada_en__isnull=False)
    elif f["estado"] == Estado.BORRADOR:
        qs = qs.filter(estado=Estado.BORRADOR, coebsa__autorizada_en__isnull=True)
    elif f["estado"]:
        qs = qs.filter(estado=f["estado"])
    if f["proveedor"]:
        qs = qs.filter(proveedor_id=f["proveedor"])
    if periodo is not None:
        qs = qs.filter(fecha__range=(periodo.desde, periodo.hasta))
    if f["q"]:
        qs = buscar(qs, f["q"], CAMPOS_BUSQUEDA)
    return qs.order_by("-fecha", "-pk"), f, periodo, aviso


def contar(request, consulta) -> int:
    """Número de una pestaña de vistas: mismo alcance que la lista (empresa activa y filtros)."""
    return filtrar(request, consulta)[0].count()


def _fila(o, hoy) -> dict:
    estado = estado_de(o)
    abierta = o.estado not in (Estado.RECIBIDA, Estado.CANCELADA)
    vencida = bool(o.fecha_esperada and o.fecha_esperada < hoy and abierta)
    return {"o": o, "estado": NOMBRE_ESTADO[estado], "tono": TONOS[estado], "firmas": firmas_de(o.coebsa),
            "para": para_de(o.coebsa), "vencida": vencida, "abierta": abierta}  # fmt: skip


@requiere("ordenes_compra.ver")
def ordenes(request):
    from .vistas_comunes import consulta_sin

    qs, filtros, periodo, aviso = filtrar(request)
    pagina = paginar(request, qs, 25)
    hoy = timezone.localdate()
    sin_periodo = consulta_sin(request, {*CLAVES_PERIODO, "pagina"})
    return render(request, "abasto/compras/ordenes.html", {
        "pagina": pagina, "filas": [_fila(o, hoy) for o in pagina], "filtros": filtros, "estados": ESTADOS,
        "proveedores": proveedores(), "periodo": periodo, "aviso_periodo": aviso, "sin_periodo": sin_periodo,
        "con_periodo": f"{sin_periodo}&periodo=este_mes" if sin_periodo else "periodo=este_mes",
        "consulta": consulta_sin(request, {"pagina"}), "hay_filtros": any(filtros.values()) or periodo is not None,
        "puede_crear": roles.puede_accion(request.user, "ordenes_compra", "crear"),
        "form_chips": FiltrosOrdenes(request.GET), "ver_costos": ve_costos_de_compra(request.user),
    })  # fmt: skip


@requiere("ordenes_compra.ver")
def exportar(request):
    if request.GET.get("backlog") == "1":
        return _exportar_backlog(request)
    qs, filtros, periodo, _ = filtrar(request)
    if request.method == "POST":
        # «Exportar las elegidas»: las casillas de la lista, dentro del mismo alcance (empresa activa y filtros).
        qs = qs.filter(pk__in=[i for i in request.POST.getlist("ids") if i.isdigit()])
    columnas = [
        Columna("folio", "Folio"), Columna("fecha", "Fecha", "fecha"), Columna("proveedor", "Proveedor", ancho=32),
        Columna("razon", "Razón social"), Columna("estado", "Estado"), Columna("firmas", "Autorización"),
        Columna("entrega", "Entrega estimada", "fecha"), Columna("para", "Para"),
    ]  # fmt: skip
    if ve_costos_de_compra(request.user):
        columnas[6:6] = [Columna("moneda", "Moneda"), Columna("subtotal", "Subtotal", "dinero"),
                         Columna("iva", "IVA", "dinero"), Columna("total", "Total", "dinero")]  # fmt: skip
    filas = [
        {"folio": o.folio, "fecha": o.fecha, "proveedor": o.proveedor.nombre,
         "razon": o.coebsa.razon_social.nombre_corto, "estado": NOMBRE_ESTADO[estado_de(o)],
         "firmas": firmas_de(o.coebsa), "moneda": o.moneda, "subtotal": o.subtotal - o.descuento,
         "iva": o.traslados - o.retenciones, "total": o.total, "entrega": o.fecha_esperada, "para": para_de(o.coebsa)}
        for o in qs[:5000]
    ]  # fmt: skip
    elegidos = [("Búsqueda", filtros["q"]), ("Estado", NOMBRE_ESTADO.get(filtros["estado"], ""))]
    usuario = request.user.get_full_name() or request.user.get_username()
    metadatos = Metadatos(por=usuario, filtros=[(k, v) for k, v in elegidos if v])
    tabla = Tabla("Órdenes de compra", columnas, filas, periodo=periodo)
    return respuesta_excel(tabla, "Ordenes de compra", metadatos=metadatos)


def _exportar_backlog(request):
    """El backlog: lo que falta por recibir, una fila por partida pendiente de las órdenes enviadas o recibidas en
    parte. No sigue los filtros de la lista (es todo lo pendiente), sí el alcance: empresa activa y, para Ventas, solo
    lo de sus ventas y sin lo que se paga al proveedor."""
    costos = ve_costos_de_compra(request.user)
    columnas = [
        Columna("folio", "Orden"), Columna("fecha", "Fecha", "fecha"), Columna("proveedor", "Proveedor", ancho=32),
        Columna("razon", "Razón social"), Columna("estado", "Estado"), Columna("para", "Para", ancho=24),
        Columna("entrega", "Entrega estimada", "fecha"), Columna("plazo", "Tiempo de entrega", ancho=20),
        Columna("codigo", "Código"), Columna("descripcion", "Descripción", ancho=40), Columna("unidad", "Unidad"),
        Columna("pedido", "Pedido", "decimal"), Columna("recibido", "Recibido", "decimal"),
        Columna("pendiente", "Pendiente", "decimal"),
    ]  # fmt: skip
    if costos:
        columnas += [Columna("moneda", "Moneda"), Columna("costo", "Costo unitario", "dinero"),
                     Columna("importe", "Importe pendiente", "dinero")]  # fmt: skip
    ordenes = (_base(request).filter(estado__in=Estado.por_recibir())
               .prefetch_related("partidas__coebsa").order_by("fecha_esperada", "fecha", "pk"))  # fmt: skip
    filas = []
    for o in ordenes[:2000]:
        recibido = compras.recibido_por_partida(o)
        for p in o.partidas.all():
            pendiente = p.cantidad - recibido.get(p.pk, 0)
            if pendiente <= 0:
                continue
            propio = getattr(p, "coebsa", None)
            filas.append({
                "folio": o.folio, "fecha": o.fecha, "proveedor": o.proveedor.nombre,
                "razon": o.coebsa.razon_social.nombre_corto, "estado": NOMBRE_ESTADO[estado_de(o)],
                "para": para_de(o.coebsa), "entrega": o.fecha_esperada,
                "plazo": (propio.tiempo_entrega if propio else "") or o.coebsa.tiempo_entrega,
                "codigo": p.codigo, "descripcion": p.descripcion, "unidad": p.unidad_texto, "pedido": p.cantidad,
                "recibido": recibido.get(p.pk, 0), "pendiente": pendiente, "moneda": o.moneda,
                "costo": p.costo_unitario, "importe": (pendiente * p.costo_unitario).quantize(CENTAVO),
            })  # fmt: skip
    usuario = request.user.get_full_name() or request.user.get_username()
    tabla = Tabla("Backlog de compras", columnas, filas)
    return respuesta_excel(tabla, "Backlog de compras", metadatos=Metadatos(por=usuario))


def _orden(usuario, pk):
    orden = ordenes_visibles(usuario, OrdenCompra.objects.filter(pk=pk, coebsa__isnull=False)).select_related(
        "proveedor", "coebsa__razon_social", "coebsa__para_cliente", "coebsa__orden_trabajo", "coebsa__cotizacion",
        "coebsa__primera_firma", "coebsa__autorizada_por",
    ).first()  # fmt: skip
    if orden is None:
        raise Http404
    return orden


def acciones_de(usuario, orden) -> dict:
    ficha = orden.coebsa
    autorizador = Autorizador.objects.filter(usuario=usuario, activo=True).exists()
    borrador = orden.estado == Estado.BORRADOR
    if ficha.primera_firma_id is None:
        firma = roles.bandera(usuario, "autorizar_compra") or autorizador
    else:
        firma = autorizador and ficha.primera_firma_id != usuario.pk
    autoriza = roles.bandera(usuario, "autorizar_compra")
    return {
        "editar": borrador and roles.puede_accion(usuario, "ordenes_compra", "crear"),
        "autorizar": borrador and not ficha.autorizada and firma,
        "segunda": ficha.primera_firma_id is not None,
        "enviar": borrador and ficha.autorizada and autoriza,
        "recibir": orden.estado in Estado.por_recibir() and roles.bandera(usuario, "recibir_compra"),
        "cancelar": orden.estado not in (Estado.RECIBIDA, Estado.CANCELADA) and autoriza,
    }


@requiere("ordenes_compra.ver")
def detalle(request, pk):
    orden = _orden(request.user, pk)
    recibido = compras.recibido_por_partida(orden)
    partidas = list(orden.partidas.select_related("producto", "coebsa"))
    for p in partidas:
        p.recibido = recibido.get(p.pk, 0)
        p.pendiente = p.cantidad - p.recibido
        p.tono_recibido = "bien" if p.pendiente <= 0 else ("aviso" if p.recibido else "neutro")
    pedido = sum((p.cantidad for p in partidas), 0)
    llegado = sum((p.recibido for p in partidas), 0)
    recepciones = orden.recepciones.select_related("coebsa", "creado_por").prefetch_related("partidas")
    estado = estado_de(orden)
    hoy = timezone.localdate()
    recepciones = list(recepciones)
    solicitudes = list(solicitudes_visibles(request.user, SolicitudCompra.objects.filter(partidas__partida_compra__orden=orden)).distinct())
    acciones = acciones_de(request.user, orden)
    vencida = _fila(orden, hoy)["vencida"]
    ver_costos = ve_costos_de_compra(request.user)
    # La corrección de costo al recibir es una nota de texto: sin_campos no la alcanza.
    registros = historial(orden) if ver_costos else sin_campos(
        historial(orden).exclude(datos__has_key="costo_factura"), CAMPOS_DE_COSTO
    )
    registro = fichas.ficha_oc(
        request.user, orden, estado=estado, tono=TONOS[estado], nombre_estado=NOMBRE_ESTADO[estado], vencida=vencida,
        pedido=pedido, llegado=llegado, para=para_de(orden.coebsa), registros=registros,
        recepciones=recepciones, solicitudes=solicitudes,
    )  # fmt: skip
    return render(request, "abasto/compras/orden_detalle.html", {
        "orden": orden, "ficha": orden.coebsa, "partidas": partidas, "estado": NOMBRE_ESTADO[estado],
        "sin_costo": [p for p in partidas if not p.costo_unitario] if orden.editable else [],
        "tono": TONOS[estado], "acciones": acciones, "recepciones": recepciones,
        "pedido": pedido, "llegado": llegado, "con_descuento": any(p.descuento_porcentaje for p in partidas),
        "vencida": vencida, "para": para_de(orden.coebsa), "solicitudes": solicitudes, "form_cancelar": MotivoForm(),
        "ver_costos": ver_costos,
        "desglose": desglose(compras.calculo(partidas, orden.moneda)),
        "con_letra": importe_con_letra(orden.total, orden.moneda), "miga": orden.folio,
        "siguiente": siguiente_unica(acciones, ("autorizar", "enviar", "recibir")), **registro,
    })  # fmt: skip


def _accion(request, pk, permitido: str, hacer, mensaje: str):
    orden = _orden(request.user, pk)
    url = reverse("compras:orden_detalle", args=[orden.pk])
    if not acciones_de(request.user, orden)[permitido]:
        return responder(request, url, "No puedes hacer eso con esta orden.", ok=False)
    try:
        resultado = hacer(orden)
    except ValidationError as error:
        return responder(request, url, error.messages[0], ok=False)
    return responder(request, url, mensaje if isinstance(mensaje, str) else mensaje(resultado))


@require_POST
@requiere("ordenes_compra.ver")
def autorizar(request, pk):
    def mensaje(ficha):
        return "Orden autorizada." if ficha.autorizada else "Primera firma registrada. Falta la de un autorizador."

    return _accion(request, pk, "autorizar", lambda o: servicios.autorizar_oc(o, request.user), mensaje)


@require_POST
@requiere("ordenes_compra.ver")
def enviar(request, pk):
    return _accion(request, pk, "enviar", lambda o: servicios.enviar_oc(o, request.user),
                   "La orden quedó enviada al proveedor.")  # fmt: skip


@require_POST
@requiere("ordenes_compra.ver")
def cancelar(request, pk):
    form = MotivoForm(request.POST)
    motivo = form.cleaned_data["motivo"] if form.is_valid() else ""
    return _accion(request, pk, "cancelar", lambda o: servicios.cancelar_oc(o, request.user, motivo),
                   "La orden quedó cancelada.")  # fmt: skip


def contexto_pdf(orden, ver_costos: bool = True) -> dict:
    ficha = orden.coebsa
    partidas = list(orden.partidas.select_related("coebsa"))
    return {**documentos.contexto(orden), "ficha": ficha, "para": para_de(ficha), "partidas": partidas,
            "ver_costos": ver_costos}  # fmt: skip


def html_pdf(orden, ver_costos: bool = True) -> str:
    return render_to_string("abasto/compras/orden_pdf.html", contexto_pdf(orden, ver_costos))


@require_safe
@requiere("ordenes_compra.ver")
def pdf(request, pk):
    """El PDF en el navegador (?descargar=1 lo baja; ?html=1 da el HTML, para revisarlo sin WeasyPrint)."""
    orden = _orden(request.user, pk)
    html = html_pdf(orden, ve_costos_de_compra(request.user))
    if request.GET.get("html"):
        return HttpResponse(html)
    try:
        contenido = html_a_pdf(html)
    except DependenciaFaltante as error:
        return responder(request, reverse("compras:orden_detalle", args=[orden.pk]), str(error), ok=False)
    respuesta = HttpResponse(contenido, content_type="application/pdf")
    nombre = f"Orden de compra {orden.folio} - {orden.proveedor.nombre[:40]}.pdf"
    respuesta["Content-Disposition"] = disposicion(nombre, adjunto=bool(request.GET.get("descargar")))
    return respuesta
