"""Captura de la orden (alta y edición del borrador con sus partidas en la misma pantalla), su recálculo en el servidor
y las recepciones.

La pantalla usa `djangom/documentos/captura.js`, como ventas (renglones, autocompletar del producto, recálculo): busca
en `buscar_producto` (el costo como precio propuesto) y manda el formulario a `calcular`, que responde lo mismo que el
de ventas. El navegador no suma nada: los montos salen de servicios.calculo (djangom.impuestos).

Guardar, recibir y revertir van por el ejecutor (`compras.crear`, `.editar`, `.recibir`, `.revertir_recepcion`); el
error del servicio se reparte en el formulario igual que antes (`vistas.validacion_de`).
"""

from django.core.exceptions import ValidationError
from django.http import JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from djangom import acciones, permisos
from djangom.documentos.forms import MotivoForm, renglones, repartir
from djangom.documentos.vistas import totales as totales_html
from djangom.formato import dinero, numero_campo
from djangom.permisos import requiere
from djangom.web.vistas import MensajeDeError, errores_por_campo, es_htmx, id_entero, quiere_json, responder

from . import inventario, servicios
from .acciones import recepcion_visible
from .forms import OrdenForm, RecepcionForm, filas_de, inicial_de, partidas_formset
from .models import Estado, OrdenCompra
from .vistas import url_detalle, validacion_de

PLANTILLA = "djangom/compras/captura.html"


def previa(orden: OrdenCompra, form: OrdenForm, formset) -> dict:
    """Lo que la captura pinta sin guardar: {"renglones": {prefijo: {...}}, "totales": html, "error": texto}. Corre la
    misma preparación y el mismo cálculo que guardar; un renglón con error se pinta sin importe."""
    form.is_valid()
    formset.is_valid()
    filas = filas_de(formset)
    error_general = ""
    preparadas, documento = [], None
    for _ in range(2):
        try:
            preparadas, documento = servicios.vista_previa(orden, [d for _, d in filas])
            break
        except ValidationError as error:
            if not hasattr(error, "error_dict"):
                error_general = error.messages[0]
                filas = []
                continue
            repartir(error, form, filas)
            filas = [(f, d) for f, d in filas if not f.errors]
    por_form = {id(f): p for (f, _), p in zip(filas, preparadas, strict=False)}
    por_prefijo = {}
    for f in formset.forms:
        p = por_form.get(id(f))
        por_prefijo[f.prefix] = {
            "importe": dinero(p.importe, orden.moneda) if p is not None else "—",
            "sugerido": numero_campo(p.costo_unitario, 2) if p is not None else "",
            "unidad": p.unidad_texto if p is not None else "",
            "errores": [str(e) for lista in f.errors.values() for e in lista],
        }
    return {
        "renglones": por_prefijo,
        "totales": totales_html(orden, documento, error_general),
        "error": error_general,
    }


def _previa_guardada(orden: OrdenCompra) -> dict:
    """La vista previa de un borrador recién abierto: sus importes guardados, sin recalcular."""
    partidas = list(orden.partidas.all())
    por_prefijo = {
        f"partidas-{i}": {"importe": dinero(p.importe, orden.moneda), "sugerido": "", "unidad": p.unidad_texto,
                          "errores": []}
        for i, p in enumerate(partidas)
    }  # fmt: skip
    return {
        "renglones": por_prefijo,
        "totales": totales_html(orden, servicios.calculo(partidas, orden.moneda)),
        "error": "",
    }


def _pagina(request, orden, form, formset, *, status=200, vista=None):
    vista = vista or previa(orden, form, formset)
    filas = []
    for f in formset.forms:
        info = vista["renglones"].get(f.prefix, {})
        filas.append((f, {**info, "unidad": info.get("unidad") or f.initial.get("unidad", "")}))
    contexto = {
        "filas": filas,
        "orden": orden if orden.pk else None,
        "form": form,
        "formset": formset,
        "titulo": f"Editar {orden.titulo}" if orden.pk else "Nueva orden de compra",
        "url_calcular": reverse("djangom_compras:calcular"),
        "url_buscar": reverse("djangom_compras:buscar_producto"),
        "previa": vista,
    }
    return render(request, PLANTILLA, contexto, status=status)


def _mensaje_de_error(form, formset) -> MensajeDeError:
    errores = errores_por_campo(form)
    for f in formset.forms:
        errores.update(errores_por_campo(f))
    if formset.non_form_errors():
        errores.setdefault("__all__", []).extend(formset.non_form_errors())
    primero = next((m for lista in errores.values() for m in lista), "Revisa los datos.")
    mensaje = MensajeDeError(f"Revisa los datos: {primero}" if len(errores) > 1 else str(primero))
    mensaje.errores = errores
    return mensaje


def _pk(valor):
    return getattr(valor, "pk", valor)


def _entrada(form: OrdenForm, filas) -> dict:
    """Lo capturado como la entrada de compras.crear y compras.editar: objetos por su id."""
    encabezado = {c: _pk(v) for c, v in form.datos().items()}
    partidas = [
        {"id": d.id, "producto": _pk(d.producto), "descripcion": d.descripcion, "cantidad": d.cantidad,
         "costo_unitario": d.costo_unitario, "descuento_porcentaje": d.descuento_porcentaje}
        for _, d in filas
    ]  # fmt: skip
    return {**encabezado, "partidas": partidas}


def _captura(request, orden: OrdenCompra):
    nueva = orden.pk is None
    if request.method != "POST":
        if nueva:
            inicial = {"fecha": timezone.localdate(), "comprador": request.user.pk}
            proveedor = id_entero(request.GET.get("proveedor") or "")
            if proveedor:
                inicial["proveedor"] = proveedor
            form = OrdenForm(initial=inicial, instance=orden, usuario=request.user)
            formset = partidas_formset(initial=[{"cantidad": 1, "ORDER": 1}])
            return _pagina(request, orden, form, formset)
        form = OrdenForm(instance=orden, usuario=request.user)
        formset = partidas_formset(initial=inicial_de(orden))
        return _pagina(request, orden, form, formset, vista=_previa_guardada(orden))
    form = OrdenForm(request.POST, instance=orden, usuario=request.user)
    formset = partidas_formset(request.POST)
    datos_validos = form.is_valid() and formset.is_valid()
    filas = filas_de(formset) if formset.is_valid() else []
    if datos_validos and not any(f.errors for f in renglones(formset)):
        entrada = _entrada(form, filas)
        if nueva:
            nombre, entrada["token"] = "compras.crear", form.cleaned_data.get("token")
        else:
            nombre, entrada["id"] = "compras.editar", orden.pk
        try:
            guardada = acciones.ejecutar(nombre, request.user, entrada).valor
        except acciones.ErrorDeAccion as error:
            repartir(validacion_de(error), form, filas)
        else:
            mensaje = f"Se guardó la orden {guardada.folio}." if nueva else "Se guardaron los cambios."
            destino = url_detalle(guardada)
            return responder(request, destino, mensaje, datos={"id": guardada.pk, "url": destino})
    defecto = reverse("djangom_compras:listado") if nueva else url_detalle(orden)
    if es_htmx(request) or quiere_json(request):
        return responder(request, defecto, _mensaje_de_error(form, formset), ok=False)
    return _pagina(request, orden, form, formset, status=422)


@requiere("compras.editar")
def nueva(request):
    return _captura(request, OrdenCompra())


@requiere("compras.editar")
def editar(request, pk):
    orden = permisos.obtener(request.user, OrdenCompra, pk=pk)
    if not orden.editable:
        estado = orden.get_estado_display().lower()
        return responder(request, url_detalle(orden), f"Solo se edita un borrador; está {estado}.", ok=False)
    return _captura(request, orden)


@require_POST
@requiere("compras.editar")
def calcular(request):
    """Recálculo de la captura (JSON): {"ok", "renglones": {prefijo: {importe, sugerido, unidad, errores}},
    "totales": html, "error"}. No guarda nada."""
    pk = id_entero(request.POST.get("orden") or "")
    orden = permisos.obtener(request.user, OrdenCompra, pk=pk) if pk else OrdenCompra()
    if orden.pk and not orden.editable:
        return JsonResponse({"ok": False, "error": "Esta orden ya no es un borrador: recarga la página."}, status=409)
    form = OrdenForm(request.POST, instance=orden, usuario=request.user)
    formset = partidas_formset(request.POST)
    return JsonResponse({"ok": True, **previa(orden, form, formset)})


def _primer_error(form) -> str:
    for campo, errores in form.errors.items():
        etiqueta = form.fields[campo].label if campo in form.fields else ""
        return f"{etiqueta}: {errores[0]}" if etiqueta else str(errores[0])
    return "Revisa los datos."


@requiere("compras.editar")
def recibir(request, pk):
    """Registrar lo que llegó: cada partida pendiente con su cantidad (lo pendiente de inicio)."""
    orden = permisos.obtener(request.user, OrdenCompra.objects.select_related("proveedor"), pk=pk)
    if orden.estado not in Estado.por_recibir():
        return responder(request, url_detalle(orden), "Solo una orden enviada recibe mercancía.", ok=False)
    form = RecepcionForm(
        request.POST or None, orden=orden, pendientes=servicios.pendientes(orden),
        initial={"fecha": timezone.localdate()},
    )  # fmt: skip
    if request.method == "POST" and form.is_valid():
        llegadas = [{"partida": pk, "cantidad": c} for pk, c in form.cantidades().items() if c is not None]
        datos = {"id": orden.pk, "partidas": llegadas, "fecha": form.cleaned_data["fecha"],
                 "notas": form.cleaned_data["notas"], "almacen": form.cleaned_data.get("almacen")}  # fmt: skip
        try:
            hecha = acciones.ejecutar("compras.recibir", request.user, datos).valor
        except acciones.ErrorDeAccion as error:
            error = validacion_de(error)
            if hasattr(error, "error_dict"):
                for campo, mensajes in error.message_dict.items():
                    form.add_error(campo if campo in form.fields else None, mensajes)
            else:
                form.add_error(None, error)
        else:
            mensaje = f"Se registró la recepción {hecha.numero}."
            return responder(request, url_detalle(orden), mensaje, ancla="recepciones")
    contexto = {"orden": orden, "form": form, "con_inventario": inventario.activo()}
    if request.method == "POST":
        return responder(request, url_detalle(orden), _primer_error(form), ok=False, form=form,
                         plantilla="djangom/compras/recibir.html", contexto=contexto)  # fmt: skip
    return render(request, "djangom/compras/recibir.html", contexto)


@require_POST
@requiere("compras.editar")
def revertir_recepcion(request, pk):
    hecha = recepcion_visible(request.user, pk)
    form = MotivoForm(request.POST, prefix="revertir")
    motivo = form.cleaned_data["motivo"] if form.is_valid() else ""
    destino = url_detalle(hecha.orden)
    try:
        acciones.ejecutar("compras.revertir_recepcion", request.user, {"id": hecha.pk, "motivo": motivo})
    except acciones.ErrorDeAccion as error:
        mensaje = validacion_de(error).messages[0]
        return responder(request, destino, mensaje, ok=False, ancla="recepciones")
    return responder(request, destino, f"Se revirtió la recepción {hecha.numero}.", ancla="recepciones")
