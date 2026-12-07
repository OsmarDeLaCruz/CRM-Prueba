"""CRM: listado (tabla y tablero), alta y detalle de la oportunidad con sus acciones.

Leer pide «crm.ver»; cambiar, «crm.editar» (crear, puede_accion «crear»). Ventas ve solo lo suyo (alcance registrado
en comercial.apps) y lo ajeno responde 404. Las escrituras van por comercial.servicios y djangom.embudo.servicios.
"""

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import NoReverseMatch, reverse
from django.utils import timezone
from django.utils.text import Truncator
from django.views.decorators.http import require_http_methods, require_POST
from djangom import formato, permisos
from djangom.actividades.models import Actividad
from djangom.actividades.servicios import del_objeto
from djangom.adjuntos import servicios as adjuntos
from djangom.adjuntos.descarga import servir
from djangom.adjuntos.models import Adjunto
from djangom.auditoria import historial
from djangom.conf import ajuste
from djangom.documentos.forms import nombre_de_usuario
from djangom.embudo import servicios as embudo
from djangom.embudo.formularios import PerderForm
from djangom.embudo.models import Oportunidad
from djangom.exportar import Columna, Metadatos, Tabla, respuesta_excel
from djangom.periodo import CLAVES_PERIODO
from djangom.permisos import requiere
from djangom.web.vistas import paginar, responder

from catalogos.vistas_clientes import form_rapido_para
from nucleo.empresa import empresa_por_defecto
from nucleo.montos import a_mxn, tipo_cambio_de
from nucleo.roles import bandera

from . import crm
from . import servicios as s
from .formularios_crm import (
    AdjuntoForm,
    DatosForm,
    LigarForm,
    MoverForm,
    NuevaOportunidadForm,
    SeguimientoForm,
)
from .models import DESCRIPCION_FORECAST, CategoriaForecast
from .tablero_crm import TableroCrm
from .vistas_cotizaciones import visibles

TONO_CATEGORIA = {"comprometido": "bien", "comprometido_riesgo": "aviso", "potencial": "activo", "omitido": "neutro"}


def url_o_vacio(nombre: str, *args) -> str:
    try:
        return reverse(nombre, args=args)
    except NoReverseMatch:
        return ""


def _tablero(request):
    t = TableroCrm()
    t.preparar(request)
    puede_mover = crm.puede_editar(request.user)
    return {
        "tablero": t,
        "columnas": t.armar(request, puede_mover),
        "puede_mover": puede_mover,
        "url_mover": reverse("comercial:crm_tablero_mover"),
        "tablero_id": "dm-tablero-crm",
        **t.contexto(request),
    }


@requiere("crm.ver")
def lista(request, vista=None):
    vista = vista or ("tablero" if request.GET.get("vista") == "tablero" else "tabla")
    filtros = crm.FiltrosCrm(request.GET, usuario=request.user)
    periodo = crm.periodo_cierre(request.GET)
    hoy = timezone.localdate()
    vencidas = crm.base(request).filter(crm.vencidas_q(hoy)).count()
    contexto = {
        "plantilla_base": ajuste("PLANTILLA_BASE", "djangom/base.html"),
        "vista": vista,
        "ve_forecast": bandera(request.user, "ver_forecast"),
        "filtros": filtros,
        "periodo": periodo or crm.periodo_de_vacio(request),
        "con_periodo": periodo is not None,
        "vencidas": vencidas,
        "hay_filtros": crm.hay_filtros(filtros, periodo),
        "puede_crear": crm.puede_crear(request.user),
        "ve_todo": crm.ve_todo(request.user),
        "hoy": hoy,
        "parametros": request.GET.urlencode(),
        "sin_vista": _sin(request.GET, "vista", "pagina"),
        "sin_periodo": _sin(request.GET, "pagina", "cierre_on", *(f"{crm.PREFIJO_CIERRE}_{c}" for c in CLAVES_PERIODO)),
        "vista_tablero": "vista=tablero" if vista == "tablero" else "",
    }
    if vista == "tablero":
        contexto |= _tablero(request)
    else:
        qs = crm.ordenadas(crm.filtrar(crm.base(request), filtros, periodo))
        pagina = paginar(request, qs, 50)
        filas = list(pagina.object_list)
        cotizaciones = crm.ligadas(filas)
        contexto["marca_filtrada"] = crm.marca_filtrada(filtros)
        montos = crm.importes(cotizaciones.values(), contexto["marca_filtrada"])
        for o in filas:
            o.cotizacion = cotizaciones.get(o.pk)
            o.importes = montos.get(o.cotizacion.pk) if o.cotizacion else None
            o.en_mxn = crm.equivalente_mxn(o)
        contexto |= {"pagina": pagina, "filas": filas, "total": pagina.paginator.count,
                     "sin_pagina": _sin(request.GET, "pagina")}  # fmt: skip
    return render(request, "comercial/crm/lista.html", contexto)


COLUMNAS_EXCEL = [
    Columna("titulo", "Oportunidad", ancho=40), Columna("cliente", "Cliente", ancho=32),
    Columna("vendedor", "Vendedor", ancho=20), Columna("etapa", "Etapa"), Columna("probabilidad", "Probabilidad (%)", "entero"),
    Columna("categoria", "Categoría"), Columna("cotizacion", "Cotización"), Columna("moneda", "Moneda"),
    Columna("venta", "Venta o monto estimado", "dinero"), Columna("costo", "Costo", "dinero"),
    Columna("mxn", "Equivalente MXN", "dinero"), Columna("cierre", "Cierre estimado", "fecha"),
    Columna("accion", "Próxima acción", ancho=32), Columna("fecha_accion", "Fecha de la acción", "fecha"),
]  # fmt: skip


@require_http_methods(["GET", "HEAD", "POST"])
@requiere("crm.ver")
def exportar(request):
    """Excel de la consulta del listado (mismos filtros y alcance: Ventas solo lo suyo, empresa activa); por POST,
    solo las elegidas («ids») cruzadas con esa misma consulta, para que un id ajeno no se cuele."""
    filtros = crm.FiltrosCrm(request.GET, usuario=request.user)
    periodo = crm.periodo_cierre(request.GET)
    qs = crm.ordenadas(crm.filtrar(crm.base(request), filtros, periodo))
    if request.method == "POST":
        qs = qs.filter(pk__in=[i for i in request.POST.getlist("ids") if i.isdigit()])
    ops = list(qs[:5000])
    cotizaciones = crm.ligadas(ops)
    montos = crm.importes(cotizaciones.values(), crm.marca_filtrada(filtros))
    filas = []
    for o in ops:
        cot = cotizaciones.get(o.pk)
        o.importes = montos.get(cot.pk) if cot else None
        ficha = getattr(o, "ficha", None)
        venta, moneda = (o.importes.venta, o.importes.moneda) if o.importes else (o.monto, o.moneda)
        filas.append({
            "titulo": o.titulo, "cliente": o.contacto.nombre if o.contacto else "",
            "vendedor": nombre_de_usuario(o.responsable) if o.responsable else "", "etapa": o.etapa.nombre,
            "probabilidad": o.probabilidad_efectiva if o.etapa.abierta else None,
            "categoria": ficha.get_categoria_forecast_display() if ficha else "",
            "cotizacion": cot.folio if cot else "", "moneda": moneda, "venta": venta,
            "costo": o.importes.costo if o.importes else None,
            "mxn": a_mxn(venta, moneda, tipo_cambio_de(moneda)),  # None (celda vacía) si falta el tipo de cambio
            "cierre": o.cierre_estimado, "accion": ficha.proxima_accion if ficha else "",
            "fecha_accion": ficha.fecha_proxima_accion if ficha else None,
        })  # fmt: skip
    datos = getattr(filtros, "cleaned_data", {})
    vendedor = dict(filtros.fields["vendedor"].choices).get(datos.get("vendedor")) if "vendedor" in filtros.fields else ""
    elegidos = [
        ("Búsqueda", datos.get("q")), ("Vendedor", vendedor if datos.get("vendedor") else ""),
        ("Etapa", str(datos["etapa"]) if datos.get("etapa") else ""),
        ("Categoría", dict(filtros.fields["categoria"].choices).get(datos.get("categoria")) if datos.get("categoria") else ""),
        ("Estado", dict(crm.ESTADOS).get(datos.get("estado") or "abierta")), ("Marca o línea", datos.get("marca")),
        ("Monto mínimo", formato.dinero(datos["monto_min"], "MXN") if datos.get("monto_min") is not None else ""),
        ("Solo acciones vencidas", "Sí" if datos.get("vencidas") else ""),
    ]  # fmt: skip
    metadatos = Metadatos(por=nombre_de_usuario(request.user), filtros=[(k, v) for k, v in elegidos if v])
    return respuesta_excel(Tabla("Oportunidades", COLUMNAS_EXCEL, filas, periodo=periodo), "CRM", metadatos=metadatos)


def contar(request, consulta) -> int:
    """Contador de las vistas guardadas: los mismos filtros y alcance que la tabla."""
    filtros = crm.FiltrosCrm(consulta, usuario=request.user)
    return crm.filtrar(crm.base(request), filtros, crm.periodo_cierre(consulta)).count()


def _sin(params, *claves) -> str:
    copia = params.copy()
    for c in claves:
        copia.pop(c, None)
    return copia.urlencode()


@requiere("crm.ver", editar="crm.editar")
def nueva(request):
    if not crm.puede_crear(request.user):
        return permisos.sin_permiso(request, modulo="crm")
    form = NuevaOportunidadForm(request.POST or None, initial={"razon_social": empresa_por_defecto(request)})
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        try:
            o = s.crear_oportunidad(
                request.user, razon_social=d["razon_social"],
                datos={k: d[k] for k in ("titulo", "contacto", "notas", "monto", "moneda", "etapa", "cierre_estimado")},
                ficha={"categoria_forecast": d["categoria_forecast"]},
            )  # fmt: skip
        except ValidationError as error:
            _errores_a_form(form, error)
        else:
            messages.success(request, f"Se creó «{o}».")
            return redirect("comercial:oportunidad_detalle", o.pk)
    contexto = {"form": form, "form_rapido": form_rapido_para(request.user)}
    return render(request, "comercial/crm/nueva.html", contexto, status=422 if form.errors else 200)


def _errores_a_form(form, error: ValidationError) -> None:
    if hasattr(error, "error_dict"):
        for campo, errores in error.error_dict.items():
            form.add_error(campo if campo in form.fields else None, errores)
    else:
        form.add_error(None, error.messages)


def _oportunidad(request, pk) -> Oportunidad:
    qs = crm.base(request)
    try:
        return qs.get(pk=pk)
    except Oportunidad.DoesNotExist:
        raise Http404("Oportunidad no encontrada") from None


def _detalle(request, o, status=200, **formas):
    editable = crm.puede_editar(request.user)
    cotizacion = crm.ligadas([o]).get(o.pk)
    importes = crm.importes([cotizacion]).get(cotizacion.pk) if cotizacion else None
    seguimientos = list(
        del_objeto(o, Actividad.objects.filter(extra__seguimiento=True)).select_related("responsable")
        .prefetch_related("siguientes").order_by("-cerrada_en", "-pk")
    )  # fmt: skip
    resultado = request.GET.get("resultado", "")
    if resultado.isdigit():
        seguimientos = [a for a in seguimientos if str(a.extra.get("resultado")) == resultado]
    ficha = o.ficha
    contexto = {
        "o": o,
        "ficha": ficha,
        "editable": editable and o.etapa.abierta,
        "puede_editar": editable,
        "cotizacion": cotizacion,
        "url_cotizacion": url_o_vacio("comercial:cotizacion_detalle", cotizacion.pk) if cotizacion else "",
        "url_nueva_cotizacion": _url_nueva_cotizacion(o),
        "importes": importes,
        "seguimientos": seguimientos,
        "resultado_elegido": resultado,
        "adjuntos": list(adjuntos.adjuntos_de(o).select_related("subido_por")),
        "registros": list(historial(o).select_related("usuario")[:50]),
        "descripcion_categoria": DESCRIPCION_FORECAST.get(ficha.categoria_forecast, ""),
        "tono_categoria": TONO_CATEGORIA.get(ficha.categoria_forecast, "neutro"),
        "form": formas.get("form") or DatosForm(initial=DatosForm.inicial(o), accion_actual=ficha.proxima_accion),
        "mover_form": formas.get("mover_form") or MoverForm(initial={"etapa": o.etapa_id}),
        "perder_form": formas.get("perder_form") or PerderForm(),
        "seguimiento_form": formas.get("seguimiento_form") or SeguimientoForm(),
        "adjunto_form": formas.get("adjunto_form") or AdjuntoForm(),
        "ligar_form": formas.get("ligar_form") or LigarForm(oportunidad=o, cotizaciones=visibles(request.user)),
        "categorias": [(c.label, DESCRIPCION_FORECAST[c]) for c in CategoriaForecast],
    }
    contexto["resultados"] = contexto["seguimiento_form"].fields["resultado"].queryset
    contexto.update(_ficha(request, o, contexto))
    return render(request, "comercial/crm/detalle.html", contexto, status=status)


def _ficha(request, o, contexto) -> dict:
    """Cabecera con etapas del embudo, la etapa siguiente como acción primaria, línea de tiempo (seguimientos,
    documentos e historial; con un resultado elegido, solo esos seguimientos) y las otras oportunidades del cliente."""
    from djangom.embudo.models import Etapa
    from djangom.ui.registro import Cabecera, Relacionado, eventos_de_historial

    from . import fichas

    ficha = contexto["ficha"]
    etapas = list(Etapa.objects.filter(activa=True))
    registros = contexto["registros"]
    desde = None
    if o.etapa.perdida:
        pk = fichas.estado_anterior(registros, "etapa", o.etapa_id)
        desde = next((e for e in etapas if str(e.pk) == str(pk)), None)
    alerta = ficha.accion_vencida
    estado, tono = ("Ganada", "bien") if o.etapa.ganada else (("Perdida", "error") if o.etapa.perdida else
                                                                ("Abierta", "info"))  # fmt: skip
    url_cliente = url_o_vacio("catalogos:cliente_detalle", o.contacto_id)
    cab = Cabecera(
        titulo=o.titulo, estado=estado, estado_tono=tono, icono=fichas.svg("embudo"),
        subtitulo=f"{ficha.razon_social.nombre_corto} · {o.etapa.nombre} · {ficha.get_categoria_forecast_display()}",
        claves=fichas.claves_oportunidad(o, ficha, url_cliente),
        etapas=fichas.etapas_de_oportunidad(o, etapas, desde=desde, alerta=alerta),
    )  # fmt: skip
    eventos = [fichas.evento_de_seguimiento(a) for a in contexto["seguimientos"]]
    if not contexto["resultado_elegido"]:
        eventos += [fichas.evento_de_adjunto(a, reverse("comercial:oportunidad_adjunto", args=[o.pk, a.pk]))
                    for a in contexto["adjuntos"]]  # fmt: skip
        eventos += eventos_de_historial(registros)
    abiertas = [e for e in etapas if e.abierta]
    etapa_siguiente = None
    if o.etapa in abiertas and abiertas.index(o.etapa) + 1 < len(abiertas):
        etapa_siguiente = abiertas[abiertas.index(o.etapa) + 1]
    otras = crm.base(request).filter(contacto_id=o.contacto_id).exclude(pk=o.pk).order_by("-creado")
    filas = [(x.titulo, reverse("comercial:oportunidad_detalle", args=[x.pk]),
              "bien" if x.etapa.ganada else ("error" if x.etapa.perdida else "info"), x.etapa.nombre,
              formato.dinero(x.monto, x.moneda)) for x in otras[:5]]  # fmt: skip
    otras_rel = Relacionado(f"Otras oportunidades de {o.contacto.nombre_comercial or o.contacto.nombre}", filas,
                            icono=fichas.svg("embudo"), cuenta=otras.count() if len(filas) == 5 else len(filas),
                            vacio="Es la única oportunidad de este cliente.")  # fmt: skip
    return {"cab": cab, "miga": Truncator(o.titulo).chars(40), "eventos": eventos, "etapa_siguiente": etapa_siguiente, "otras": otras_rel,
            "url_cliente": url_cliente}  # fmt: skip


def _url_nueva_cotizacion(o) -> str:
    base = url_o_vacio("comercial:cotizacion_nueva")
    return f"{base}?cliente={o.contacto_id}&oportunidad={o.pk}" if base else ""


@requiere("crm.ver")
def detalle(request, pk):
    return _detalle(request, _oportunidad(request, pk))


def _accion(vista):
    """POST con crm.editar sobre una oportunidad visible; el ValidationError del servicio vuelve como aviso."""

    @require_POST
    @requiere("crm.editar")
    def envuelta(request, pk, *args, **kwargs):
        o = _oportunidad(request, pk)
        defecto = reverse("comercial:oportunidad_detalle", args=[o.pk])
        try:
            return vista(request, o, defecto, *args, **kwargs)
        except ValidationError as error:
            return responder(request, defecto, " ".join(error.messages), ok=False)

    envuelta.__name__ = vista.__name__
    return envuelta


@_accion
def editar(request, o, defecto):
    form = DatosForm(request.POST, accion_actual=o.ficha.proxima_accion)
    if not form.is_valid():
        return _detalle(request, o, 422, form=form)
    d = form.cleaned_data
    try:
        s.editar_oportunidad(o, request.user, datos={k: d[k] for k in DatosForm.DE_OPORTUNIDAD},
                             ficha={k: d[k] for k in DatosForm.DE_FICHA})  # fmt: skip
    except ValidationError as error:
        _errores_a_form(form, error)
        return _detalle(request, o, 422, form=form)
    return responder(request, defecto, "Se guardaron los datos de la oportunidad.")


@_accion
def mover(request, o, defecto):
    form = MoverForm(request.POST)
    if not form.is_valid():
        return _detalle(request, o, 422, mover_form=form)
    embudo.mover(o, form.cleaned_data["etapa"], request.user)
    return responder(request, defecto, f"Pasó a «{form.cleaned_data['etapa']}».")


@_accion
def ganar(request, o, defecto):
    if not o.etapa.abierta:
        raise ValidationError("La oportunidad ya está cerrada.")
    embudo.ganar(o, request.user)
    return responder(request, defecto, f"«{o}» se ganó.")


@_accion
def perder(request, o, defecto):
    form = PerderForm(request.POST)
    if not form.is_valid():
        return _detalle(request, o, 422, perder_form=form)
    if not o.etapa.abierta:
        raise ValidationError("La oportunidad ya está cerrada.")
    embudo.perder(o, request.user, form.cleaned_data["motivo"], nota=form.cleaned_data["nota"])
    return responder(request, defecto, f"«{o}» quedó como perdida.")


@_accion
def reabrir(request, o, defecto):
    embudo.reabrir(o, request.user)
    return responder(request, defecto, f"«{o}» se reabrió.")


@_accion
def seguimiento(request, o, defecto):
    form = SeguimientoForm(request.POST)
    if not form.is_valid():
        return _detalle(request, o, 422, seguimiento_form=form)
    try:
        s.registrar_seguimiento(o, request.user, **form.cleaned_data)
    except ValidationError as error:
        _errores_a_form(form, error)
        return _detalle(request, o, 422, seguimiento_form=form)
    return responder(request, defecto, "Se registró el seguimiento.", ancla="seguimientos")


@_accion
def ligar(request, o, defecto):
    form = LigarForm(request.POST, oportunidad=o, cotizaciones=visibles(request.user))
    if not form.is_valid():
        return _detalle(request, o, 422, ligar_form=form)
    s.ligar_cotizacion(o, request.user, form.cleaned_data["cotizacion"])
    return responder(request, defecto, f"Se ligó la cotización {form.cleaned_data['cotizacion'].folio}.")


@_accion
def desligar(request, o, defecto):
    s.ligar_cotizacion(o, request.user, None)
    return responder(request, defecto, "Se desligó la cotización. La cotización no se borró.")


@_accion
def adjunto_subir(request, o, defecto):
    form = AdjuntoForm(request.POST, request.FILES)
    if not form.is_valid():
        return _detalle(request, o, 422, adjunto_form=form)
    try:
        adjuntos.subir(o, form.cleaned_data["archivo"], request.user)
    except ValidationError as error:
        _errores_a_form(form, error)
        return _detalle(request, o, 422, adjunto_form=form)
    return responder(request, defecto, "Se subió el documento.", ancla="documentos")


def _adjunto(o, adjunto_pk) -> Adjunto:
    try:
        return adjuntos.adjuntos_de(o).get(pk=adjunto_pk)
    except Adjunto.DoesNotExist:
        raise Http404("Documento no encontrado") from None


@_accion
def adjunto_archivar(request, o, defecto, adjunto_pk):
    adjunto = _adjunto(o, adjunto_pk)
    adjuntos.archivar(adjunto, request.user)
    return responder(request, defecto, f"Se quitó «{adjunto.nombre}».", ancla="documentos")


@requiere("crm.ver")
def adjunto_descargar(request, pk, adjunto_pk):
    return servir(_adjunto(_oportunidad(request, pk), adjunto_pk))

