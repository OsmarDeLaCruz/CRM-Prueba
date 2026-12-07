"""Remisiones: listado con pendientes de facturar y préstamos vencidos, exportar, alta (manual, desde cotización
aceptada o desde OT), corrección mientras esté abierta y sin salida, detalle y PDF. Las acciones del detalle están en
vistas_remisiones_acciones.py.

Ver pide «remisiones.ver»; crear, puede_accion «crear»; corregir, facturar, devolver y cancelar, «editar» (solo
Dirección y Administración); confirmar salida, «inventario» «editar».
"""

from collections import defaultdict
from decimal import Decimal

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models import Sum
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import NoReverseMatch, reverse
from django.utils import timezone
from django.views.decorators.cache import never_cache
from djangom.auditoria import historial
from djangom.catalogo.models import Producto
from djangom.contactos.models import Contacto
from djangom.exportar import Columna, Tabla, respuesta_excel
from djangom.periodo import CLAVES_PERIODO, periodo_y_aviso
from djangom.permisos import requiere
from djangom.texto import buscar
from djangom.web.vistas import paginar

from nucleo.alcance import remisiona_cotizacion, remisiona_ot, remisiones_visibles
from nucleo.empresa import de_mis_empresas, empresa_por_defecto, filtrar_por_empresa
from nucleo.roles import puede_accion

from . import fichas, servicios, servicios_equipos
from .chips import FiltrosRemisiones
from .forms_remisiones import CABECERA, PartidasFormSet, RemisionForm
from .models import CON_DEVOLUCION, EstadoRemision, OrdenTrabajo, Remision, TipoRemision, salidas_pendientes
from .vistas_comun import consulta_sin, data_url, errores_a_form, responder_pdf

R = EstadoRemision
TONO_ESTADO = {"abierta": "activo", "facturada": "bien", "devuelta": "neutro", "vencida": "error",
               "cancelada": "neutro"}  # fmt: skip
ORDENES = {"fecha": ("-fecha", "-folio"), "fecha_asc": ("fecha", "folio"), "folio": ("-folio",),
           "folio_asc": ("folio",), "total": ("-total", "-folio"), "total_asc": ("total", "folio")}  # fmt: skip


SALIDA_PENDIENTE = "Salida pendiente (por descontar)"


def _url(nombre, *args):
    try:
        return reverse(nombre, args=args)
    except NoReverseMatch:
        return ""


def _detalle(remision, ancla=None):
    return reverse("operacion:remision_detalle", args=[remision.pk]) + (f"#{ancla}" if ancla else "")


def devolucion(remision, hoy) -> tuple[str, str]:
    """(texto, tono) de la columna Devolución: solo préstamo y prueba."""
    if remision.tipo not in CON_DEVOLUCION or not remision.fecha_limite_devolucion:
        return "", ""
    if remision.estado == R.DEVUELTA:
        return "Devuelta", "bien"
    if not remision.activa:
        return "", ""
    dias = (remision.fecha_limite_devolucion - hoy).days
    if dias < 0:
        return f"Vencida hace {-dias} {'día' if dias == -1 else 'días'}", "error"
    if dias <= 3:
        return ("Vence hoy" if dias == 0 else f"Vence en {dias} {'día' if dias == 1 else 'días'}"), "aviso"
    return "", ""


def filtrar(request, g=None):
    """(consulta, filtros, periodo, aviso) de la lista; `g` es request.GET o la consulta de una vista guardada."""
    g = request.GET if g is None else g
    qs = filtrar_por_empresa(remisiones_visibles(request.user, Remision.objects.select_related("cliente", "razon_social")),
                             request)  # fmt: skip
    q = (g.get("q") or "").strip()
    if q:
        qs = buscar(qs, q, ["folio", "oc_cliente", "factura", "cliente__nombre"])
    f = {"q": q, "tipo": g.get("tipo") or "", "estado": g.get("estado") or "", "cliente": None,
         "orden": g.get("orden") if g.get("orden") in ORDENES else "fecha"}  # fmt: skip
    if f["tipo"] in TipoRemision.values:
        qs = qs.filter(tipo=f["tipo"])
    if f["estado"] == "pendiente_facturar":
        qs = qs.filter(tipo=TipoRemision.VENTA, estado=R.ABIERTA)
    elif f["estado"] == "salida_pendiente":
        qs = salidas_pendientes(qs)
    elif f["estado"] in R.values:
        qs = qs.filter(estado=f["estado"])
    if (g.get("cliente") or "").isdigit():
        f["cliente"] = Contacto.objects.filter(pk=g["cliente"]).first()
        if f["cliente"]:
            qs = qs.filter(cliente=f["cliente"])
    periodo, aviso = periodo_y_aviso(g, timezone.localdate(), defecto=None)
    if periodo is not None:
        qs = qs.filter(fecha__range=(periodo.desde, periodo.hasta))
    return qs.order_by(*ORDENES[f["orden"]]), f, periodo, aviso


def contar(request, consulta) -> int:
    """Número de una pestaña de vistas: mismo alcance que la lista (empresa activa y filtros)."""
    return filtrar(request, consulta)[0].count()


def _por_moneda(qs) -> list[tuple[str, Decimal]]:
    return [(r["moneda"], r["suma"]) for r in qs.values("moneda").annotate(suma=Sum("total")).order_by("moneda")]


@requiere("remisiones.ver")
def remisiones(request):
    hoy = timezone.localdate()
    qs, f, periodo, aviso = filtrar(request)
    pagina = paginar(request, qs, 25)
    filas = [(r, (hoy - r.fecha).days, *devolucion(r, hoy)) for r in pagina.object_list]
    base = filtrar_por_empresa(remisiones_visibles(request.user, Remision.objects.select_related("cliente")), request)
    pendientes = base.filter(tipo=TipoRemision.VENTA, estado=R.ABIERTA).order_by("fecha", "folio")
    vencidas = base.filter(estado=R.VENCIDA).order_by("fecha_limite_devolucion")
    sin_periodo = consulta_sin(request, {*CLAVES_PERIODO, "pagina"})
    return render(request, "operacion/remisiones/listado.html", {
        "pagina": pagina, "filas": filas, "f": f, "tipos": TipoRemision.choices,
        "estados": [*R.choices, ("pendiente_facturar", "Pendiente de facturar"), ("salida_pendiente", SALIDA_PENDIENTE)],
        "clientes": Contacto.objects.filter(es_cliente=True, activo=True).order_by("nombre"),
        "periodo": periodo, "aviso_periodo": aviso, "sin_periodo": sin_periodo,
        "con_periodo": f"{sin_periodo}&periodo=este_mes" if sin_periodo else "periodo=este_mes",
        "consulta": consulta_sin(request, {"pagina"}), "consulta_orden": consulta_sin(request, {"pagina", "orden"}),
        "hay_filtros": bool(f["q"] or f["tipo"] or f["estado"] or f["cliente"] or periodo),
        "pendientes": pendientes[:8], "n_pendientes": pendientes.count(), "suma_pendientes": _por_moneda(pendientes),
        "vencidas": [(r, (hoy - r.fecha_limite_devolucion).days) for r in vencidas[:8]],
        "n_vencidas": vencidas.count(), "tonos": TONO_ESTADO, "hoy": hoy,
        "puede_crear": puede_accion(request.user, "remisiones", "crear"), "form_chips": FiltrosRemisiones(request.GET),
    })  # fmt: skip


@requiere("remisiones.ver")
def remisiones_exportar(request):
    hoy = timezone.localdate()
    qs, _f, periodo, _ = filtrar(request)
    if request.method == "POST":
        # «Exportar las elegidas»: las casillas de la lista, dentro del mismo alcance (empresa activa).
        qs = qs.filter(pk__in=[i for i in request.POST.getlist("ids") if i.isdigit()])
    columnas = [
        Columna("folio", "Folio", ancho=20), Columna("fecha", "Fecha", "fecha"), Columna("cliente", "Cliente", ancho=34),
        Columna("tipo", "Tipo"), Columna("estado", "Estado"), Columna("razon", "Razón social"),
        Columna("oc", "OC del cliente"), Columna("factura", "Factura"), Columna("moneda", "Moneda"),
        Columna("subtotal", "Subtotal", "dinero"), Columna("iva", "IVA", "dinero"), Columna("total", "Total", "dinero"),
        Columna("dias", "Días transcurridos", "entero"), Columna("limite", "Límite de devolución", "fecha"),
    ]  # fmt: skip
    filas = [{
        "folio": r.folio, "fecha": r.fecha, "cliente": r.cliente.nombre, "tipo": r.get_tipo_display(),
        "estado": r.get_estado_display(), "razon": r.razon_social.nombre_corto, "oc": r.oc_cliente,
        "factura": r.factura, "moneda": r.moneda, "subtotal": r.subtotal, "iva": r.iva, "total": r.total,
        "dias": (hoy - r.fecha).days, "limite": r.fecha_limite_devolucion,
    } for r in qs[:5000]]  # fmt: skip
    return respuesta_excel(Tabla("Remisiones", columnas, filas, periodo=periodo), "Remisiones")


# Alta y corrección


def _precarga(request):
    """(inicial de la cabecera, partidas, extra para guardar_remision) desde ?cotizacion= u ?ot=."""
    from comercial.models import Cotizacion

    g = request.GET
    if (g.get("cotizacion") or "").isdigit():
        cot = get_object_or_404(de_mis_empresas(Cotizacion.objects.select_related("venta", "razon_social"), request.user),
                                pk=g["cotizacion"])
        if not remisiona_cotizacion(request.user, cot):
            raise Http404
        venta = cot.venta
        partidas = servicios_equipos.partidas_de_cotizacion(cot)
        inicial = {"razon_social": cot.razon_social, "cliente": venta.cliente_id, "moneda": venta.moneda,
                   "tipo_cambio": venta.tipo_cambio, "oc_cliente": cot.oc_cliente, "aplica_iva": cot.aplica_iva}  # fmt: skip
        # La tasa no está en el formulario de la remisión: viaja aparte para que herede la de la cotización.
        extra = {"cotizacion": cot, "vendedor": venta.vendedor, "tasa_iva": cot.tasa_iva}
        return inicial, partidas, extra, f"Cotización {cot.folio}"
    if (g.get("ot") or "").isdigit():
        ot = get_object_or_404(de_mis_empresas(OrdenTrabajo.objects.select_related("razon_social", "cotizacion"), request.user),
                               pk=g["ot"])
        if not remisiona_ot(request.user, ot):
            raise Http404
        inicial = {"razon_social": ot.razon_social, "cliente": ot.cliente_id, "oc_cliente": ot.oc_cliente}
        extra = {"orden_trabajo": ot, "vendedor": ot.vendedor}
        if ot.cotizacion_id and ot.cotizacion.estado == "aceptada":
            extra["cotizacion"] = ot.cotizacion
        return inicial, servicios_equipos.partidas_de_ot(ot), extra, f"OT {ot.folio}"
    return {}, [], {}, ""


def _sin_ceros(valor):
    return f"{Decimal(valor).normalize():f}" if valor is not None else None


def _inicial_partidas(partidas):
    return [{"codigo": p.get("codigo") or (p["producto"].codigo if p.get("producto") else ""),
             "descripcion": p.get("descripcion") or "", "cantidad": _sin_ceros(p.get("cantidad")),
             "precio_unitario": _sin_ceros(p.get("precio_unitario")), "series": ", ".join(p.get("numeros_serie") or []),
             "partida_venta": p["partida_venta"].pk if p.get("partida_venta") else None} for p in partidas]  # fmt: skip


def revisar_disponible(formset, remision=None, razon_social=None, cotizacion=None) -> bool:
    """Marca bajo cada partida del catálogo lo que no alcanza en el almacén de la razón social (sumando las partidas
    del mismo producto). Cuenta como disponible lo que la propia remisión ya tenía apartado (en una corrección) y lo
    que su cotización tiene apartado, porque la remisión lo toma."""
    from almacen import servicios as almacen
    from almacen.models import Apartado, EstadoApartado

    pedido, filas = defaultdict(Decimal), defaultdict(list)
    for form in formset.forms:
        p = form.cleaned_data.get("producto") if form.cleaned_data else None
        if p is not None and p.inventariable and not form.cleaned_data.get("vacia"):
            pedido[p.pk] += form.cleaned_data.get("cantidad") or 0
            filas[p.pk].append(form)
    ok = True
    for pk, cantidad in pedido.items():
        producto = filas[pk][0].cleaned_data["producto"]
        hay = almacen.disponible(producto, razon_social)
        if remision is not None:
            hay += Apartado.objects.filter(remision=remision, producto=producto, estado=EstadoApartado.ACTIVO) \
                .aggregate(s=Sum("cantidad"))["s"] or 0  # fmt: skip
        if cotizacion is not None:
            hay += sum(a.pendiente for a in almacen.apartados_de_cotizacion(cotizacion, producto, razon_social))
        if cantidad > hay:
            ok = False
            for form in filas[pk]:
                form.add_error("cantidad", f"Sin disponible suficiente: hay {hay.normalize():f} de {producto.codigo}.")
    return ok


def _guardar(request, remision, form, formset, extra):
    if not (form.is_valid() and formset.is_valid()):
        return None
    filas = [f.cleaned_data for f in formset.forms if f.cleaned_data and not f.cleaned_data.get("vacia")]
    if not filas:
        form.add_error(None, "La remisión lleva al menos una partida.")
        return None
    razon = form.cleaned_data.get("razon_social") or (remision.razon_social if remision else None)
    cotizacion = extra.get("cotizacion") or (remision.cotizacion if remision else None)
    if not revisar_disponible(formset, remision, razon, cotizacion):
        form.add_error(None, "Hay partidas sin disponible suficiente: la remisión no se guarda.")
        return None
    from djangom.ventas.models import PartidaVenta

    partidas = [{"producto": d["producto"], "codigo": d["codigo"], "descripcion": d["descripcion"],
                 "cantidad": d["cantidad"], "precio_unitario": d.get("precio_unitario") or 0,
                 "numeros_serie": d.get("numeros_serie") or [],
                 "partida_venta": PartidaVenta.objects.filter(pk=d["partida_venta"]).first()
                 if d.get("partida_venta") else None} for d in filas]  # fmt: skip
    datos = {c: form.cleaned_data[c] for c in CABECERA}
    datos.update(extra)
    try:
        return servicios.guardar_remision(remision, request.user, datos=datos, partidas=partidas,
                                          razon_social=form.cleaned_data.get("razon_social"))  # fmt: skip
    except ValidationError as error:
        errores_a_form(form, error)
        return None


def _avisar_no_inventariables(request, remision) -> None:
    sueltas = no_inventariables(remision.partidas.select_related("producto"))
    if sueltas:
        messages.warning(request, f"No descuenta{'n' if len(sueltas) != 1 else ''} inventario (descripción libre o pieza "
                                  f"no inventariable): {', '.join(sueltas)}.")  # fmt: skip


def _productos():
    return Producto.objects.filter(activo=True).order_by("codigo").values_list("codigo", "nombre")[:1000]


@requiere("remisiones.ver", editar="remisiones.editar")
def remision_nueva(request):
    if not puede_accion(request.user, "remisiones", "crear"):
        raise Http404
    try:
        inicial, partidas, extra, origen = _precarga(request)
    except ValidationError as error:
        messages.error(request, " ".join(error.messages))
        return redirect("operacion:remision_nueva")
    inicial = {"razon_social": empresa_por_defecto(request), "fecha": timezone.localdate(), "tipo": "venta",
               "moneda": "MXN", "tipo_cambio": 1, "mostrar_precios": True, "aplica_iva": True, **inicial}  # fmt: skip
    if inicial.get("cliente") and not inicial.get("entregar_en"):
        inicial["entregar_en"] = _direccion_de(inicial["cliente"])
    form = RemisionForm(request.POST or None, initial=inicial)
    formset = PartidasFormSet(request.POST or None, initial=_inicial_partidas(partidas) or [{}], prefix="partidas")
    if request.method == "POST":
        remision = _guardar(request, None, form, formset, extra)
        if remision:
            messages.success(request, f"Remisión {remision.folio} guardada. El material quedó apartado.")
            _avisar_no_inventariables(request, remision)
            return redirect(_detalle(remision))
    return render(request, "operacion/remisiones/form.html", {
        "form": form, "formset": formset, "titulo": "Nueva remisión", "origen": origen, "productos": _productos(),
        "cancelar": reverse("operacion:remisiones"), "accion": request.get_full_path(),
    })  # fmt: skip


def _direccion_de(cliente_pk) -> str:
    from djangom.contactos.models import Direccion

    d = Direccion.objects.filter(contacto_id=cliente_pk).order_by("-principal", "pk").first()
    if d is None:
        return ""
    calle = " ".join(filter(None, [d.calle, d.numero_exterior, d.numero_interior and f"int. {d.numero_interior}"]))
    return ", ".join(filter(None, [calle, d.colonia, d.municipio, d.cp and f"CP {d.cp}"]))


@requiere("remisiones.editar")
def remision_editar(request, pk):
    remision = get_object_or_404(remisiones_visibles(request.user, Remision.objects.all()), pk=pk)
    if not puede_accion(request.user, "remisiones", "editar") or not remision.editable:
        raise Http404
    form = RemisionForm(request.POST or None, instance=remision, editando=True,
                        initial={"razon_social": remision.razon_social})  # fmt: skip
    inicial = [{"codigo": p.codigo, "descripcion": p.descripcion, "cantidad": _sin_ceros(p.cantidad),
                "precio_unitario": _sin_ceros(p.precio_unitario), "partida_venta": p.partida_venta_id,
                "series": ", ".join(p.numeros_serie)}
               for p in remision.partidas.all()]  # fmt: skip
    formset = PartidasFormSet(request.POST or None, initial=inicial, prefix="partidas")
    if request.method == "POST":
        # El ModelForm escribe en la instancia al validar: el servicio relee la remisión, no la usa.
        guardada = _guardar(request, Remision.objects.get(pk=pk), form, formset, {})
        if guardada:
            messages.success(request, f"Se corrigió la remisión {guardada.folio}.")
            _avisar_no_inventariables(request, guardada)
            return redirect(_detalle(guardada))
    return render(request, "operacion/remisiones/form.html", {
        "form": form, "formset": formset, "titulo": f"Corregir remisión {remision.folio}", "remision": remision,
        "productos": _productos(), "cancelar": _detalle(remision), "accion": request.get_full_path(),
    })  # fmt: skip


# Detalle y PDF


@never_cache
@requiere("remisiones.ver")
def remision_detalle(request, pk):
    remision = get_object_or_404(remisiones_visibles(request.user, Remision.objects.select_related(
        "cliente", "razon_social", "vendedor", "salida_confirmada_por", "cotizacion", "orden_trabajo")), pk=pk)  # fmt: skip
    hoy = timezone.localdate()
    u = request.user
    editar = puede_accion(u, "remisiones", "editar")
    partidas = list(remision.partidas.select_related("producto"))
    inventario_de_partidas(u, partidas)
    devuelto = sum((p.cantidad_devuelta for p in partidas), Decimal(0))
    puede = {
        "editar": editar and remision.editable,
        "salida": remision.activa and not remision.salida_confirmada_en and puede_accion(u, "inventario", "editar"),
        "devolver": editar and remision.activa and remision.tipo in CON_DEVOLUCION
                    and remision.salida_confirmada_en is not None,
        "facturar": editar and remision.activa,
        "cancelar": editar and remision.activa and not remision.salida_confirmada_en,
    }  # fmt: skip
    urls = {
        "url_cotizacion": _url("comercial:cotizacion_detalle", remision.cotizacion_id) if remision.cotizacion_id else "",
        "url_ot": _url("operacion:ot_detalle", remision.orden_trabajo_id) if remision.orden_trabajo_id else "",
    }  # fmt: skip
    dev = devolucion(remision, hoy)
    return render(request, "operacion/remisiones/detalle.html", {
        "r": remision, "partidas": partidas, "devuelto": devuelto, "dias": (hoy - remision.fecha).days,
        "devolucion": dev, "tono": TONO_ESTADO[remision.estado], **{f"puede_{k}": v for k, v in puede.items()},
        "puede_firmar": remision.estado != R.CANCELADA and remision.salida_confirmada_en is not None
                        and puede_accion(u, "remisiones", "crear"),
        "con_letra": servicios_letra(remision), **urls, "miga": remision.folio,
        "siguiente": fichas.siguiente_unica(puede, ("salida", "devolver", "facturar")),
        **fichas.ficha_remision(u, remision, registros=historial(remision), devolucion=dev, **urls),
    })  # fmt: skip


def inventario_de_partidas(usuario, partidas) -> None:
    """Pone en cada partida `inv`: (texto, tono, detalle, [(folio, url del kárdex)]). Reservado mientras su apartado sigue
    activo; descontado cuando ya salió (con el folio de cada salida y la liga al kárdex de ese día, si la cuenta ve
    inventario); «No inventariable» si no descuenta nada (descripción libre o pieza especial); sin apartado si se liberó
    o venció."""
    from django.contrib.contenttypes.models import ContentType
    from djangom.inventario.models import Movimiento

    from almacen.models import Apartado, EstadoApartado

    apartados = {}
    for a in Apartado.objects.filter(partida_remision__in=partidas):
        apartados.setdefault(a.partida_remision_id, []).append(a)
    ids = [str(a.pk) for lista in apartados.values() for a in lista if a.consumido]
    salidas = {}
    movimientos = Movimiento.objects.filter(referencia_tipo=ContentType.objects.get_for_model(Apartado),
                                            referencia_id__in=ids, tipo="salida").order_by("fecha")  # fmt: skip
    for m in movimientos:
        salidas.setdefault(m.referencia_id, []).append(m)
    ve_kardex = puede_accion(usuario, "inventario", "ver")
    for p in partidas:
        if p.producto_id is None or not p.producto.inventariable:
            p.inv = ("No inventariable", "neutro", "No descuenta inventario.", [])
            continue
        suyos = apartados.get(p.pk, [])
        movs = [m for a in suyos for m in salidas.get(str(a.pk), [])]
        if movs:
            ligas = []
            for m in movs:
                dia = timezone.localtime(m.fecha).date().isoformat()
                url = _url("almacen:producto_kardex", p.producto_id) + f"?desde={dia}&hasta={dia}" if ve_kardex else ""
                ligas.append((m.folio, url))
            p.inv = ("Descontado", "bien", "Salió del inventario.", ligas)
        elif any(a.estado == EstadoApartado.ACTIVO for a in suyos):
            p.inv = ("Reservado", "aviso", "Apartado: aún no sale del inventario.", [])
        else:
            p.inv = ("Sin apartado", "error", "Su apartado se liberó o venció: la salida no lo descontaría.", [])


def no_inventariables(partidas) -> list[str]:
    """Las partidas que no descuentan inventario: descripción libre o producto no inventariable."""
    return [p.codigo or p.descripcion[:40] for p in partidas if p.producto_id is None or not p.producto.inventariable]


def servicios_letra(remision) -> str:
    if not remision.mostrar_precios:
        return ""
    from djangom.documentos.letras import importe_con_letra

    return importe_con_letra(remision.total, remision.moneda)


@requiere("remisiones.ver")
def remision_pdf(request, pk):
    remision = get_object_or_404(
        remisiones_visibles(request.user, Remision.objects.select_related("cliente", "razon_social", "vendedor")), pk=pk)  # fmt: skip
    contexto = {
        "r": remision, "partidas": remision.partidas.all(), "con_letra": servicios_letra(remision),
        "firma": data_url(remision.firma), "cedula": data_url(getattr(remision.razon_social, "cedula_fiscal", None)),
        # Pagaré solo donde el material queda en manos del cliente sin pagarse: préstamo y prueba (el original lo
        # imprimía en todas, también en traslados y sin precios).
        "pagare": remision.tipo in CON_DEVOLUCION,
    }  # fmt: skip
    nombre = f"Remisión {remision.folio} - {remision.cliente.nombre[:40]}.pdf"
    return responder_pdf(request, remision, "operacion/remisiones/pdf.html", contexto, nombre, _detalle(remision))
