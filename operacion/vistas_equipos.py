"""Equipos entregados (actas de nacimiento): listado con búsqueda por serie (también en base instalada e históricos),
alta manual, ficha con sus secciones,
servicios, archivos, firmas, validar y entregar, revisión nueva y PDF.

Ver pide «equipos.ver»; capturar, «crear»; editar y firmar, «editar» (nucleo.roles.puede_accion). Un acta entregada
no se edita: se saca una revisión nueva.
"""

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import NoReverseMatch, reverse
from django.utils import timezone
from django.views.decorators.http import require_POST
from djangom import permisos
from djangom.adjuntos import servicios as adjuntos
from djangom.adjuntos.descarga import servir
from djangom.auditoria import historial
from djangom.contactos.models import Contacto
from djangom.periodo import CLAVES_PERIODO, periodo_y_aviso
from djangom.permisos import requiere
from djangom.texto import buscar
from djangom.web.vistas import paginar, responder

from catalogos.vistas_historicos import ordenes_visibles
from nucleo.empresa import de_mis_empresas, empresa_por_defecto, filtrar_por_empresa
from nucleo.roles import puede_accion

from . import fichas, servicios, servicios_equipos
from .chips import FiltrosEquipos
from .forms_equipos import ActaForm, ArchivoForm, FirmaForm, MotivoForm, ServicioForm, filas_de, series_formset
from .models import COMPONENTES_SERIE, Equipo, EquipoInstalado, EstadoActa, ServicioEquipo
from .vistas_base_instalada import url_base
from .vistas_comun import consulta_sin, data_url, errores_a_form, mensaje_de, responder_pdf

TONO_ESTADO = {"borrador": "neutro", "validado": "activo", "entregado": "bien"}
SERIES = tuple(f"series__{c}" for c in COMPONENTES_SERIE)
CAMPOS_BUSQUEDA = ("folio", *SERIES, "marca", "modelo", "cliente__nombre")
TOPE_POR_SERIE = 10


def _url(nombre, *args, query=""):
    try:
        return reverse(nombre, args=args) + (f"?{query}" if query else "")
    except NoReverseMatch:
        return ""


def _puede(request, accion):
    return puede_accion(request.user, "equipos", accion)


def _detalle(acta, ancla=None):
    return reverse("operacion:equipo_detalle", args=[acta.pk]) + (f"#{ancla}" if ancla else "")


def filtrar(request, g=None):
    """(consulta, q, estado, cliente, periodo, aviso) de la lista de actas; `g` es request.GET o la de una vista."""
    g = request.GET if g is None else g
    qs = filtrar_por_empresa(Equipo.objects.select_related("cliente", "razon_social"), request)
    q = (g.get("q") or "").strip()
    if q:
        qs = buscar(qs, q, list(CAMPOS_BUSQUEDA))
    estado = g.get("estado") or ""
    if estado in EstadoActa.values:
        qs = qs.filter(estado=estado)
    cliente = Contacto.objects.filter(pk=g.get("cliente")).first() if (g.get("cliente") or "").isdigit() else None
    if cliente:
        qs = qs.filter(cliente=cliente)
    periodo, aviso = periodo_y_aviso(g, timezone.localdate(), defecto=None)
    if periodo is not None:
        qs = qs.filter(fecha_entrega__range=(periodo.desde, periodo.hasta))
    return qs, q, estado, cliente, periodo, aviso


def buscar_por_serie(request, serie: str) -> dict:
    """Actas, base instalada y OT históricas con esa serie. Entrar a Equipos no abre las otras dos: la base instalada es
    del módulo de clientes y las OT históricas del de órdenes de trabajo, como en sus pantallas."""
    filtro = Q()
    for campo in SERIES:
        filtro |= Q(**{f"{campo}__icontains": serie})
    actas = list(de_mis_empresas(Equipo.objects.select_related("cliente"), request.user).filter(filtro).distinct()
                 .prefetch_related("series")[:TOPE_POR_SERIE])  # fmt: skip
    ve_clientes = permisos.puede(request.user, "clientes.ver")
    base = []
    if ve_clientes:
        base = [(e, url_base(e.cliente)) for e in EquipoInstalado.objects.select_related("cliente")
                .filter(numero_serie__icontains=serie)[:TOPE_POR_SERIE]]  # fmt: skip
    ordenes_qs = ordenes_visibles(request)
    ordenes = [] if ordenes_qs is None else list(ordenes_qs.filter(numero_serie__icontains=serie)[:TOPE_POR_SERIE])
    fuentes = ["las actas", *(["la base instalada"] if ve_clientes else []),
               *(["las OT históricas"] if ordenes_qs is not None else [])]  # fmt: skip
    return {"por_serie": actas, "base_por_serie": base, "ot_por_serie": ordenes, "ve_clientes": ve_clientes,
            "fuentes_serie": " y ".join(filter(None, [", ".join(fuentes[:-1]), fuentes[-1]]))}  # fmt: skip


@requiere("equipos.ver")
def equipo_serie(request):
    """Ficha única de un número de serie (exacto, sin importar mayúsculas): cada pieza de acta que lo lleva con su
    cliente, equipo, OT, remisiones (la del acta, la de la pieza y las partidas que lo nombran) y factura, sus servicios y
    documentos; además la base instalada y las OT con esa serie. Solo lo de las empresas de la cuenta."""
    from nucleo.alcance import ots_visibles, remisiones_visibles

    from .models import EquipoOT, OrdenTrabajo, PartidaRemision, Remision, SerieEquipo

    numero = (request.GET.get("numero") or "").strip()[:80]
    if not numero:
        return redirect("operacion:equipos")
    filtro = Q()
    for c in COMPONENTES_SERIE:
        filtro |= Q(**{f"{c}__iexact": numero})
    piezas = list(de_mis_empresas(SerieEquipo.objects.filter(filtro), request.user, "acta__razon_social")
                  .select_related("acta__cliente", "acta__orden_trabajo", "acta__remision", "remision")
                  .order_by("-acta__fecha", "acta__pk", "orden"))  # fmt: skip
    ve_remisiones = puede_accion(request.user, "remisiones", "ver")
    remisiones_ok = set(remisiones_visibles(request.user, Remision.objects.all()).values_list("pk", flat=True)
                        ) if ve_remisiones else set()  # fmt: skip
    # Las remisiones que la ficha puede nombrar (folio y factura): con «remisiones.ver», las que la cuenta ve; sin él
    # (Compras, Taller), las de sus empresas, como el acta, sin enlace. ligar_series y las partidas por número de serie
    # alcanzan remisiones de otra empresa del mismo cliente.
    nombrables = remisiones_ok if ve_remisiones else set(
        de_mis_empresas(Remision.objects.all(), request.user).values_list("pk", flat=True))
    ve_ots = puede_accion(request.user, "ordenes_trabajo", "ver")
    ots_ok = set(ots_visibles(request.user, de_mis_empresas(OrdenTrabajo.objects.all(), request.user))
                 .values_list("pk", flat=True)) if ve_ots else set()  # fmt: skip
    partidas = [p for p in PartidaRemision.objects.filter(numeros_serie__icontains=numero).select_related("remision")
                if any(s.lower() == numero.lower() for s in p.numeros_serie)]  # fmt: skip
    for pieza in piezas:
        acta = pieza.acta
        pieza.componentes = [t for t, v in pieza.numeros() if v.lower() == numero.lower()]
        rems = {r.pk: r for r in (acta.remision, pieza.remision) if r is not None and r.pk in nombrables}
        rems.update({p.remision.pk: p.remision for p in partidas
                     if p.remision.cliente_id == acta.cliente_id and p.remision.pk in nombrables})  # fmt: skip
        pieza.remisiones = [(r, _url("operacion:remision_detalle", r.pk) if r.pk in remisiones_ok else "")
                            for r in rems.values()]  # fmt: skip
        pieza.facturas = sorted({f for f in [acta.factura, *(r.factura for r in rems.values())] if f})
        pieza.url_ot = (_url("operacion:ot_detalle", acta.orden_trabajo_id)
                        if acta.orden_trabajo_id in ots_ok else "")  # fmt: skip
        pieza.servicios = list(acta.servicios.all())
        pieza.archivos = list(adjuntos.adjuntos_de(acta).filter(actual=True).select_related("tipo"))
    ordenes = [e for e in EquipoOT.objects.filter(numeros_serie__icontains=numero).select_related("orden_trabajo")
               if e.orden_trabajo_id in ots_ok and any(s.lower() == numero.lower() for s in e.numeros_serie)]  # fmt: skip
    ve_clientes = permisos.puede(request.user, "clientes.ver")
    base = [(e, url_base(e.cliente)) for e in EquipoInstalado.objects.select_related("cliente")
            .filter(numero_serie__iexact=numero)] if ve_clientes else []  # fmt: skip
    return render(request, "operacion/equipos/serie.html", {
        "numero": numero, "piezas": piezas, "ordenes": ordenes, "base": base, "miga": numero,
        "remisiones_sueltas": [(p.remision, _url("operacion:remision_detalle", p.remision.pk))
                               for p in partidas if p.remision.pk in remisiones_ok
                               and not any(p.remision.pk == r.pk for pz in piezas for r, _ in pz.remisiones)],
    })  # fmt: skip


def contar(request, consulta) -> int:
    """Número de una pestaña de vistas: mismo alcance que la lista (empresa activa y filtros)."""
    return filtrar(request, consulta)[0].count()


@requiere("equipos.ver")
def equipos(request):
    g = request.GET
    qs, q, estado, cliente, periodo, aviso = filtrar(request)
    serie = (g.get("serie") or "").strip()
    por_serie = buscar_por_serie(request, serie) if len(serie) >= 2 else {"por_serie": None}
    pagina = paginar(request, qs.order_by("-creado", "-pk").prefetch_related("series"), 50)
    sin_periodo = consulta_sin(request, {*CLAVES_PERIODO, "pagina"})
    return render(request, "operacion/equipos/listado.html", {
        "pagina": pagina, "actas": pagina.object_list, "q": q, "estado": estado, "estados": EstadoActa.choices,
        "cliente": cliente, "clientes": Contacto.objects.filter(es_cliente=True, activo=True).order_by("nombre"),
        "periodo": periodo, "aviso_periodo": aviso, "sin_periodo": sin_periodo,
        "con_periodo": f"{sin_periodo}&periodo=este_mes" if sin_periodo else "periodo=este_mes",
        "consulta": consulta_sin(request, {"pagina"}), "serie": serie, **por_serie,
        "hay_filtros": bool(q or estado or cliente or periodo), "puede_crear": _puede(request, "crear"),
        "tonos": TONO_ESTADO, "form_chips": FiltrosEquipos(g),
    })  # fmt: skip


def _con_series(request):
    """El POST si trae la tabla de series; si no (un envío que no la lleva), {}: las series no se tocan."""
    if request.method == "POST" and "series-TOTAL_FORMS" in request.POST:
        return request.POST
    return {} if request.method == "POST" else None


@requiere("equipos.ver", editar="equipos.editar")
def equipo_nuevo(request):
    if not _puede(request, "crear"):
        raise Http404
    form = ActaForm(request.POST or None, initial={"fecha": timezone.localdate()})
    series = series_formset(data=_con_series(request))
    razon = empresa_por_defecto(request)
    if request.method == "POST" and form.is_valid() and (series.data == {} or series.is_valid()):
        try:
            with transaction.atomic():
                acta = servicios_equipos.crear_acta(request.user, razon_social=razon, datos=form.cleaned_data)
                avisos = servicios_equipos.guardar_series(acta, request.user, filas_de(series)) if series.data else []
        except ValidationError as error:
            errores_a_form(form, error)
        else:
            messages.success(request, f"Se guardó el acta {acta.folio}.")
            for aviso in avisos:
                messages.warning(request, aviso)
            return redirect(_detalle(acta))
    return render(request, "operacion/equipos/form.html", {"form": form, "series": series, "razon": razon,
                                                           "titulo": "Nueva acta de equipo"})  # fmt: skip


def _contexto_detalle(request, acta, **extra):
    editable = acta.estado != EstadoActa.ENTREGADO and _puede(request, "editar")
    tipos = servicios_equipos.tipos_archivo_equipo()
    archivos = list(adjuntos.adjuntos_de(acta).filter(actual=True).select_related("tipo", "subido_por"))
    query = f"cliente={acta.cliente_id}&acta={acta.pk}" if acta.cliente_id else ""
    servicios_acta = list(acta.servicios.select_related("creado_por"))
    faltantes = acta.faltantes_para_entregar()
    url_ot = _url("operacion:ot_detalle", acta.orden_trabajo_id) if acta.orden_trabajo_id else ""
    url_remision = _url("operacion:remision_detalle", acta.remision_id) if acta.remision_id else ""
    puede_editar = _puede(request, "editar")
    return {
        "acta": acta, "editable": editable, "puede_editar": _puede(request, "editar"),
        "form": extra.pop("form", None) or ActaForm(instance=acta),
        "series": extra.pop("series", None) or series_formset(acta, editable=editable),
        "servicio_form": extra.pop("servicio_form", None) or ServicioForm(initial={"fecha": timezone.localdate()}),
        "archivo_form": extra.pop("archivo_form", None) or ArchivoForm(tipos=tipos),
        "firma_forms": {lado: FirmaForm(prefix=lado, initial={
            "nombre": getattr(acta, f"firma_{lado}_nombre"), "cargo": getattr(acta, f"firma_{lado}_cargo")})
            for lado in servicios_equipos.LADOS},
        "archivos": archivos, "servicios": servicios_acta, "faltantes": faltantes, "tono": TONO_ESTADO[acta.estado],
        "url_ot": url_ot, "url_remision": url_remision,
        "url_cotizar": _url("comercial:cotizacion_nueva", query=query) if query else "",
        "piezas": servicios_equipos.refaccion_identica(acta), "miga": acta.folio,
        "siguiente": fichas.siguiente_acta(puede_editar=puede_editar, estado=acta.estado, faltantes=faltantes),
        **fichas.ficha_acta(request.user, acta, registros=historial(acta), archivos=archivos, servicios=servicios_acta,
                            faltantes=faltantes, url_ot=url_ot, url_remision=url_remision),
        **extra,
    }  # fmt: skip


@requiere("equipos.ver", editar="equipos.editar")
def equipo_detalle(request, pk):
    acta = get_object_or_404(de_mis_empresas(Equipo.objects.select_related(
        "cliente", "razon_social", "orden_trabajo", "vendedor", "remision"), request.user), pk=pk)  # fmt: skip
    form = series = None
    if request.method == "POST":
        if acta.estado == EstadoActa.ENTREGADO or not _puede(request, "editar"):
            raise Http404
        form = ActaForm(request.POST, instance=Equipo.objects.get(pk=acta.pk))
        series = series_formset(acta, _con_series(request))
        if form.is_valid() and (series.data == {} or series.is_valid()):
            datos = {c: form.cleaned_data[c] for c in form.Meta.fields}
            try:
                with transaction.atomic():
                    servicios_equipos.guardar_acta(acta, request.user, datos)
                    avisos = servicios_equipos.guardar_series(acta, request.user, filas_de(series)) if series.data else []
            except ValidationError as error:
                errores_a_form(form, error)
            else:
                messages.success(request, f"Se guardó el acta {acta.folio}.")
                for aviso in avisos:
                    messages.warning(request, aviso)
                return redirect(_detalle(acta))
    return render(request, "operacion/equipos/detalle.html", _contexto_detalle(request, acta, form=form, series=series))


def _acta_editable(request, pk):
    acta = get_object_or_404(de_mis_empresas(Equipo.objects.all(), request.user), pk=pk)
    if not _puede(request, "editar"):
        raise Http404
    return acta


@require_POST
@requiere("equipos.editar")
def equipo_estado(request, pk):
    acta = _acta_editable(request, pk)
    destino = request.POST.get("destino", "")
    try:
        servicios.cambiar_estado_acta(acta, request.user, destino)
    except ValidationError as error:
        return responder(request, _detalle(acta), mensaje_de(error), ok=False)
    texto = "validada" if destino == EstadoActa.VALIDADO else "entregada"
    return responder(request, _detalle(acta), f"El acta {acta.folio} quedó {texto}.")


@require_POST
@requiere("equipos.editar")
def equipo_revision(request, pk):
    acta = _acta_editable(request, pk)
    form = MotivoForm(request.POST)
    try:
        if not form.is_valid():
            raise ValidationError({"motivo": "Escribe qué se corrige en la revisión."})
        acta = servicios_equipos.nueva_revision(acta, request.user, form.cleaned_data["motivo"])
    except ValidationError as error:
        return responder(request, _detalle(acta), mensaje_de(error), ok=False)
    return responder(request, _detalle(acta), f"El acta {acta.folio} quedó en revisión {acta.rev}.")


@require_POST
@requiere("equipos.editar")
def equipo_firma(request, pk, lado):
    acta = _acta_editable(request, pk)
    if lado not in servicios_equipos.LADOS:
        raise Http404
    form = FirmaForm(request.POST, prefix=lado)
    try:
        if not form.is_valid():
            raise ValidationError(form.errors.get("firma") or form.errors.get("nombre") or ["Revisa la firma."])
        servicios_equipos.firmar_acta(acta, request.user, lado, nombre=form.cleaned_data["nombre"],
                                      cargo=form.cleaned_data["cargo"], png=form.cleaned_data["firma"])  # fmt: skip
    except ValidationError as error:
        return responder(request, _detalle(acta, "firmas"), mensaje_de(error), ok=False)
    return responder(request, _detalle(acta, "firmas"), "Se guardó la firma.")


@require_POST
@requiere("equipos.editar")
def equipo_firma_borrar(request, pk, lado):
    acta = _acta_editable(request, pk)
    if lado not in servicios_equipos.LADOS:
        raise Http404
    try:
        servicios_equipos.borrar_firma_acta(acta, request.user, lado)
    except ValidationError as error:
        return responder(request, _detalle(acta, "firmas"), mensaje_de(error), ok=False)
    return responder(request, _detalle(acta, "firmas"), "Se quitó la firma.")


@require_POST
@requiere("equipos.editar")
def equipo_servicio(request, pk):
    acta = _acta_editable(request, pk)
    form = ServicioForm(request.POST)
    if form.is_valid():
        servicios_equipos.registrar_servicio(acta, request.user, form.cleaned_data)
        return responder(request, _detalle(acta, "servicios"), "Se registró el servicio.")
    return render(request, "operacion/equipos/detalle.html",
                  _contexto_detalle(request, acta, servicio_form=form, abrir_servicio=True), status=422)  # fmt: skip


@require_POST
@requiere("equipos.editar")
def equipo_servicio_quitar(request, pk, servicio_pk):
    acta = _acta_editable(request, pk)
    servicio = get_object_or_404(ServicioEquipo, pk=servicio_pk, equipo=acta)
    servicios_equipos.quitar_servicio(servicio, request.user)
    return responder(request, _detalle(acta, "servicios"), "Se quitó el servicio.")


@require_POST
@requiere("equipos.editar")
def equipo_archivo(request, pk):
    acta = _acta_editable(request, pk)
    form = ArchivoForm(request.POST, request.FILES, tipos=servicios_equipos.tipos_archivo_equipo())
    if form.is_valid():
        try:
            adjuntos.subir(acta, form.cleaned_data["archivo"], request.user, tipo=form.cleaned_data["tipo"])
        except ValidationError as error:
            form.add_error("archivo", error.messages)
        else:
            return responder(request, _detalle(acta, "archivos"), "Se cargó el archivo.")
    return render(request, "operacion/equipos/detalle.html",
                  _contexto_detalle(request, acta, archivo_form=form), status=422)  # fmt: skip


def _adjunto_de(acta, adjunto_pk):
    return get_object_or_404(adjuntos.adjuntos_de(acta), pk=adjunto_pk)


@requiere("equipos.ver")
def equipo_archivo_ver(request, pk, adjunto_pk):
    acta = get_object_or_404(de_mis_empresas(Equipo.objects.all(), request.user), pk=pk)
    return servir(_adjunto_de(acta, adjunto_pk), descargar=bool(request.GET.get("descargar")))


@require_POST
@requiere("equipos.editar")
def equipo_archivo_quitar(request, pk, adjunto_pk):
    acta = _acta_editable(request, pk)
    adjuntos.archivar(_adjunto_de(acta, adjunto_pk), request.user, nota=f"Quitado del acta {acta.folio}")
    return responder(request, _detalle(acta, "archivos"), "Se quitó el archivo.")


@requiere("equipos.ver")
def equipo_pdf(request, pk):
    acta = get_object_or_404(de_mis_empresas(Equipo.objects.select_related("cliente", "razon_social", "orden_trabajo"),
                                             request.user), pk=pk)
    form = ActaForm(instance=acta)
    imagenes = [{"src": data_url(a.archivo), "tipo": a.tipo.nombre if a.tipo else "", "nombre": a.nombre}
                for a in adjuntos.adjuntos_de(acta).filter(actual=True).select_related("tipo")
                if (a.mime or "").startswith("image/")][:12]  # fmt: skip
    contexto = {
        "acta": acta, "secciones": form.secciones()[:-1], "banderas": servicios_equipos.banderas(acta),
        "series": list(acta.series.all()),
        "firma_proveedor": data_url(acta.firma_proveedor), "firma_cliente": data_url(acta.firma_cliente),
        "imagenes": imagenes,
    }  # fmt: skip
    nombre = f"Acta {acta.folio}" + (f" - {acta.cliente.nombre[:40]}" if acta.cliente_id else "") + ".pdf"
    return responder_pdf(request, acta, "operacion/equipos/pdf.html", contexto, nombre, _detalle(acta))
