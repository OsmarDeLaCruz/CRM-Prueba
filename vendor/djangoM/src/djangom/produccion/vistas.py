"""Vistas de referencia de producción. Prueban el comportamiento; cada CRM hace las suyas. Toda escritura pasa por
`acciones.ejecutar`."""

from urllib.parse import urlencode

from django.http import Http404
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from djangom import acciones, permisos
from djangom.auditoria import historial
from djangom.catalogo.models import Producto
from djangom.conf import ajuste
from djangom.contactos.forms import nombre_de_usuario
from djangom.exportar import Columna, Metadatos, Tabla, respuesta_excel
from djangom.permisos import requiere
from djangom.web.vistas import errores_de, paginar, responder

from . import consultas
from .apps import MODULO
from .formularios import EtapaForm, OrdenForm
from .models import ComponenteLista, EstadoLista, EstadoOrden, Etapa, ListaMateriales, OrdenProduccion

VER = f"{MODULO}.ver"
EDITAR = f"{MODULO}.editar"
ADMINISTRAR = f"{MODULO}.administrar"
HISTORIAL_MAX = 100
RENGLONES_VACIOS = 5
MOSTRAR_RESPONSABLE = "Sin responsable"


def _sin_pagina(request) -> str:
    return urlencode([(k, v) for k, v in request.GET.items() if k != "pagina" and v])


def _url_detalle(pk: int) -> str:
    return reverse("djangom_produccion:detalle", args=[pk])


def _nombre(usuario) -> str:
    return nombre_de_usuario(usuario) if usuario else MOSTRAR_RESPONSABLE


# Consultas


@requiere(VER)
def lista(request):
    qs, filtros, periodo = consultas.filtrar(request.user, request.GET)
    pagina = paginar(request, qs, ajuste("PRODUCCION_POR_PAGINA", 50))
    contexto = {
        "pagina": pagina,
        "ordenes": pagina.object_list,
        "filtros": filtros,
        "periodo": periodo,
        "consulta": _sin_pagina(request),
        "estados": EstadoOrden.choices,
        "etapas": Etapa.objects.filter(activa=True),
        "puede_editar": permisos.puede(request.user, EDITAR),
        "seccion": "lista",
    }
    return render(request, "djangom/produccion/ordenes.html", contexto)


def _metadatos(request, periodo, *elegidos) -> Metadatos:
    filtros = [(k, v) for k, v in elegidos if v]
    if periodo is not None:
        filtros.append(("Periodo", periodo.etiqueta))
    return Metadatos(por=nombre_de_usuario(request.user), filtros=filtros)


@requiere(VER)
def exportar(request):
    qs, filtros, periodo = consultas.filtrar(request.user, request.GET)
    columnas = [
        Columna("folio", "Folio"),
        Columna("producto", "Producto", ancho=30),
        Columna("cantidad", "Cantidad", "decimal", decimales=4),
        Columna("estado", "Estado"),
        Columna("etapa", "Etapa"),
        Columna("responsable", "Responsable"),
        Columna("fecha", "Fecha", "fecha"),
        Columna("compromiso", "Compromiso", "fecha"),
    ]
    filas = [
        {
            "folio": o.folio, "producto": str(o.producto), "cantidad": o.cantidad, "estado": o.get_estado_display(),
            "etapa": o.etapa.nombre if o.etapa_id else "", "responsable": _nombre(o.responsable), "fecha": o.fecha,
            "compromiso": o.fecha_compromiso,
        }
        for o in qs
    ]  # fmt: skip
    return respuesta_excel(
        Tabla("Órdenes", columnas, filas), "Ordenes de produccion",
        metadatos=_metadatos(request, periodo, ("Búsqueda", filtros["q"])),
    )  # fmt: skip


@requiere(VER)
def retrasos(request):
    filas, aviso, periodo = consultas.retrasos(request.user, request.GET)
    return render(request, "djangom/produccion/retrasos.html", {
        "ordenes": filas, "aviso": aviso, "periodo": periodo, "consulta": _sin_pagina(request), "seccion": "retrasos",
    })  # fmt: skip


@requiere(VER)
def retrasos_exportar(request):
    filas, _, periodo = consultas.retrasos(request.user, request.GET)
    columnas = [
        Columna("folio", "Folio"),
        Columna("producto", "Producto", ancho=30),
        Columna("estado", "Estado"),
        Columna("responsable", "Responsable"),
        Columna("compromiso", "Compromiso", "fecha"),
        Columna("terminada", "Terminada", "fecha"),
        Columna("dias", "Días de retraso", "entero"),
    ]
    datos = [
        {
            "folio": o.folio, "producto": str(o.producto), "estado": o.get_estado_display(),
            "responsable": _nombre(o.responsable), "compromiso": o.fecha_compromiso,
            "terminada": timezone.localdate(o.terminada_en) if o.terminada_en else None, "dias": o.dias_retraso,
        }
        for o in filas
    ]  # fmt: skip
    return respuesta_excel(
        Tabla("Retrasos", columnas, datos), "Retrasos de produccion", metadatos=_metadatos(request, periodo)
    )


@requiere(VER)
def variacion(request):
    filas, totales, periodo, aviso = consultas.variacion_de_costo(request.user, request.GET)
    return render(request, "djangom/produccion/variacion.html", {
        "filas": filas, "totales": totales, "periodo": periodo, "aviso": aviso, "consulta": _sin_pagina(request),
        "seccion": "variacion",
    })  # fmt: skip


@requiere(VER)
def variacion_exportar(request):
    filas, _, periodo, _ = consultas.variacion_de_costo(request.user, request.GET)
    columnas = [
        Columna("folio", "Folio"),
        Columna("producto", "Producto", ancho=30),
        Columna("terminada", "Terminada", "fecha"),
        Columna("producido", "Producido", "decimal", decimales=4),
        Columna("estandar", "Estándar", "dinero"),
        Columna("real", "Real", "dinero"),
        Columna("diferencia", "Diferencia", "dinero"),
        Columna("fraccion", "Variación", "porcentaje", decimales=2),
        Columna("sin_absorber", "Sin absorber", "dinero"),
    ]
    datos = [
        {
            "folio": f.orden.folio, "producto": str(f.orden.producto),
            "terminada": timezone.localdate(f.orden.terminada_en), "producido": f.producido,
            "estandar": f.variacion.estandar, "real": f.variacion.real, "diferencia": f.variacion.diferencia,
            "fraccion": f.variacion.fraccion, "sin_absorber": f.sin_absorber,
        }
        for f in filas
    ]  # fmt: skip
    return respuesta_excel(
        Tabla("Variación de costo", columnas, datos), "Variacion de costo", periodo=periodo,
        metadatos=_metadatos(request, periodo),
    )  # fmt: skip


# Orden


@requiere(VER)
def detalle(request, pk):
    qs = consultas.visibles(request.user).select_related("lista", "lista__producto")
    orden = get_object_or_404(qs, pk=pk)
    materiales = orden.materiales.select_related("producto").prefetch_related("consumos__movimiento")
    contexto = {
        "o": orden,
        "materiales": materiales,
        "avances": orden.avances.select_related("movimiento"),
        "faltantes": consultas.faltantes(orden),
        "costos": consultas.costos_de(orden),
        "dias_retraso": consultas.dias_de_retraso(orden),
        "puede_editar": permisos.puede(request.user, EDITAR),
        "puede_administrar": permisos.puede(request.user, ADMINISTRAR),
        "registros": historial(orden)[:HISTORIAL_MAX],
    }
    return render(request, "djangom/produccion/detalle.html", contexto)


def _a_formulario(form, error: acciones.ErrorDeAccion) -> None:
    for e in error.errores or [{"campo": "", "mensaje": error.mensaje}]:
        form.add_error(e["campo"] if e["campo"] in form.fields else None, e["mensaje"])


def _guardar(request, form, orden=None):
    defecto = _url_detalle(orden.pk) if orden else reverse("djangom_produccion:lista")
    pagina = {"o": orden, "titulo": f"Editar {orden}" if orden else "Nueva orden"}
    if form.is_valid():
        nombre = "produccion.editar" if orden else "produccion.crear"
        entrada = {"id": orden.pk, **form.datos()} if orden else form.datos()
        try:
            hecho = acciones.ejecutar(nombre, request.user, entrada)
        except acciones.ErrorDeAccion as error:
            _a_formulario(form, error)
        else:
            return responder(request, _url_detalle(hecho.valor["id"]), "Se guardó la orden.", datos={"id": hecho.valor["id"]})
    return responder(
        request, defecto, errores_de(form), ok=False, form=form, plantilla="djangom/produccion/orden_form.html",
        contexto=pagina,
    )  # fmt: skip


@requiere(EDITAR)
def nueva(request):
    if request.method == "POST":
        return _guardar(request, OrdenForm(request.POST))
    form = OrdenForm(initial={"venta": request.GET.get("venta") or None})
    return render(request, "djangom/produccion/orden_form.html", {"form": form, "titulo": "Nueva orden"})


@requiere(EDITAR)
def editar(request, pk):
    orden = permisos.obtener(request.user, OrdenProduccion, pk=pk)
    if request.method == "POST":
        return _guardar(request, OrdenForm(request.POST, orden=orden), orden)
    iniciales = {
        "producto": orden.producto_id, "cantidad": orden.cantidad, "almacen_materiales": orden.almacen_materiales_id,
        "almacen_destino": orden.almacen_destino_id, "venta": orden.venta_id, "responsable": orden.responsable_id,
        "fecha_compromiso": orden.fecha_compromiso, "notas": orden.notas,
    }  # fmt: skip
    form = OrdenForm(initial=iniciales, orden=orden)
    return render(request, "djangom/produccion/orden_form.html", {"form": form, "o": orden, "titulo": f"Editar {orden}"})


def _accion(request, pk, nombre: str, datos: dict, mensaje: str):
    orden = permisos.obtener(request.user, OrdenProduccion, pk=pk)
    try:
        acciones.ejecutar(nombre, request.user, {"id": orden.pk, **datos})
    except acciones.NoEncontrado:
        raise Http404("Orden no encontrada") from None
    except acciones.ErrorDeAccion as error:
        return responder(request, _url_detalle(orden.pk), error.mensaje, ok=False)
    return responder(request, _url_detalle(orden.pk), mensaje, datos={"id": orden.pk})


@require_POST
@requiere(EDITAR)
def liberar(request, pk):
    return _accion(request, pk, "produccion.liberar", {}, "Se liberó la orden.")


@require_POST
@requiere(EDITAR)
def reservar(request, pk):
    parcial = request.POST.get("parcial") == "1"
    return _accion(request, pk, "produccion.reservar", {"parcial": parcial}, "Se apartaron los materiales.")


@require_POST
@requiere(EDITAR)
def soltar_reservas(request, pk):
    return _accion(request, pk, "produccion.soltar_reservas", {}, "Se soltaron las reservas.")


@require_POST
@requiere(EDITAR)
def consumir(request, pk):
    partida = {
        "material": request.POST.get("material"), "cantidad": request.POST.get("cantidad"),
        "es_merma": request.POST.get("es_merma") == "1", "nota": request.POST.get("nota", ""),
    }  # fmt: skip
    return _accion(request, pk, "produccion.consumir", {"partidas": [partida]}, "Se registró la salida.")


@require_POST
@requiere(EDITAR)
def avance(request, pk):
    datos = {"cantidad": request.POST.get("cantidad"), "terminar": request.POST.get("terminar") == "1",
             "nota": request.POST.get("nota", "")}  # fmt: skip
    return _accion(request, pk, "produccion.registrar_avance", datos, "Se registró el avance.")


@require_POST
@requiere(EDITAR)
def terminar(request, pk):
    return _accion(request, pk, "produccion.terminar", {}, "Se terminó la orden.")


@require_POST
@requiere(ADMINISTRAR)
def cancelar(request, pk):
    return _accion(request, pk, "produccion.cancelar", {"motivo": request.POST.get("motivo", "")}, "Se canceló la orden.")


@require_POST
@requiere(ADMINISTRAR)
def revertir_consumo(request, pk):
    datos = {"consumo": request.POST.get("consumo"), "motivo": request.POST.get("motivo", "")}
    return _accion(request, pk, "produccion.revertir_consumo", datos, "Se revirtió el consumo.")


@require_POST
@requiere(ADMINISTRAR)
def revertir_avance(request, pk):
    datos = {"avance": request.POST.get("avance"), "motivo": request.POST.get("motivo", "")}
    return _accion(request, pk, "produccion.revertir_avance", datos, "Se revirtió el avance.")


# Etapas


@requiere(VER)
def etapas(request):
    form = EtapaForm(request.POST or None)
    if request.method == "POST":
        if not permisos.puede(request.user, ADMINISTRAR):
            raise Http404("Sin permiso")
        if form.is_valid():
            try:
                acciones.ejecutar("produccion.guardar_etapa", request.user, form.cleaned_data)
            except acciones.ErrorDeAccion as error:
                _a_formulario(form, error)
            else:
                return responder(request, reverse("djangom_produccion:etapas"), "Se guardó la etapa.")
    return render(request, "djangom/produccion/etapas.html", {
        "etapas": Etapa.objects.all(), "form": form, "puede_administrar": permisos.puede(request.user, ADMINISTRAR),
        "seccion": "etapas",
    })  # fmt: skip


# Listas de materiales


@requiere(VER)
def listas(request):
    qs = ListaMateriales.objects.select_related("producto")
    estado = request.GET.get("estado")
    if estado in EstadoLista.values:
        qs = qs.filter(estado=estado)
    pagina = paginar(request, qs, ajuste("PRODUCCION_POR_PAGINA", 50))
    return render(request, "djangom/produccion/listas.html", {
        "pagina": pagina, "listas": pagina.object_list, "estado": estado, "estados": EstadoLista.choices,
        "puede_editar": permisos.puede(request.user, EDITAR), "consulta": _sin_pagina(request), "seccion": "listas",
    })  # fmt: skip


@requiere(VER)
def lista_materiales(request, pk):
    lista_m = get_object_or_404(ListaMateriales.objects.select_related("producto"), pk=pk)
    return render(request, "djangom/produccion/lista_materiales.html", {
        "lista": lista_m, "componentes": lista_m.componentes.select_related("producto"), "usada": lista_m.usada,
        "puede_editar": permisos.puede(request.user, EDITAR),
        "puede_administrar": permisos.puede(request.user, ADMINISTRAR), "registros": historial(lista_m)[:HISTORIAL_MAX],
    })  # fmt: skip


class _CodigoDesconocido(Exception):
    pass


def _componentes_del_post(request) -> list[dict]:
    """Los renglones con código; se ignoran los vacíos. Códigos en lugar de un select: un catálogo no cabe en uno."""
    filas = zip(request.POST.getlist("codigo"), request.POST.getlist("cantidad"), request.POST.getlist("merma"), strict=False)
    componentes = []
    for codigo, cantidad, merma in filas:
        codigo = codigo.strip()
        if not codigo:
            continue
        producto = Producto.objects.filter(codigo__iexact=codigo, activo=True).first()
        if producto is None:
            raise _CodigoDesconocido(f"No hay producto activo con el código «{codigo}».")
        componentes.append({"producto": producto.pk, "cantidad": cantidad, "merma": merma or "0"})
    return componentes


def _pagina_lista(request, lista_m, error: str = "", producto_pk=None):
    filas = []
    if request.method == "POST":
        filas = list(zip(request.POST.getlist("codigo"), request.POST.getlist("cantidad"), request.POST.getlist("merma"), strict=False))
    elif lista_m is not None:
        filas = [(c.producto.codigo, c.cantidad, c.merma)
                 for c in ComponenteLista.objects.filter(lista=lista_m).select_related("producto")]  # fmt: skip
    return render(request, "djangom/produccion/lista_form.html", {
        "lista": lista_m, "filas": filas, "vacios": range(RENGLONES_VACIOS), "error": error, "producto": producto_pk,
        "productos": Producto.objects.filter(activo=True, inventariable=True).order_by("codigo"),
        "notas": request.POST.get("notas", lista_m.notas if lista_m else ""),
    }, status=400 if error else 200)  # fmt: skip


@requiere(EDITAR)
def lista_nueva(request):
    if request.method != "POST":
        return _pagina_lista(request, None)
    try:
        hecho = acciones.ejecutar("produccion.crear_lista", request.user, {
            "producto": request.POST.get("producto"), "componentes": _componentes_del_post(request),
            "notas": request.POST.get("notas", ""),
        })  # fmt: skip
    except _CodigoDesconocido as error:
        return _pagina_lista(request, None, str(error), request.POST.get("producto"))
    except acciones.ErrorDeAccion as error:
        return _pagina_lista(request, None, error.mensaje, request.POST.get("producto"))
    url = reverse("djangom_produccion:lista_materiales", args=[hecho.valor["id"]])
    return responder(request, url, "Se creó la lista en borrador.", datos={"id": hecho.valor["id"]})


@requiere(EDITAR)
def lista_editar(request, pk):
    lista_m = get_object_or_404(ListaMateriales, pk=pk)
    if request.method != "POST":
        return _pagina_lista(request, lista_m)
    try:
        acciones.ejecutar("produccion.editar_lista", request.user, {
            "id": lista_m.pk, "componentes": _componentes_del_post(request), "notas": request.POST.get("notas", ""),
        })  # fmt: skip
    except _CodigoDesconocido as error:
        return _pagina_lista(request, lista_m, str(error))
    except acciones.ErrorDeAccion as error:
        return _pagina_lista(request, lista_m, error.mensaje)
    return responder(request, lista_m.get_absolute_url(), "Se guardó la lista.", datos={"id": lista_m.pk})


def _accion_lista(request, pk, nombre: str, datos: dict, mensaje: str):
    lista_m = get_object_or_404(ListaMateriales, pk=pk)
    try:
        hecho = acciones.ejecutar(nombre, request.user, {"id": lista_m.pk, **datos})
    except acciones.ErrorDeAccion as error:
        return responder(request, lista_m.get_absolute_url(), error.mensaje, ok=False)
    url = reverse("djangom_produccion:lista_materiales", args=[hecho.valor["id"]])
    return responder(request, url, mensaje, datos={"id": hecho.valor["id"]})


@require_POST
@requiere(EDITAR)
def lista_version(request, pk):
    return _accion_lista(request, pk, "produccion.nueva_version", {}, "Se sacó una versión nueva en borrador.")


@require_POST
@requiere(ADMINISTRAR)
def lista_publicar(request, pk):
    return _accion_lista(request, pk, "produccion.publicar_lista", {}, "Se publicó la lista.")


@require_POST
@requiere(ADMINISTRAR)
def lista_retirar(request, pk):
    datos = {"motivo": request.POST.get("motivo", "")}
    return _accion_lista(request, pk, "produccion.retirar_lista", datos, "Se retiró la lista.")
