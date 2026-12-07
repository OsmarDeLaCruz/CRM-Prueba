"""Captura de la venta (alta y edición del borrador con sus partidas en la misma pantalla), su recálculo en el
servidor y las entregas.

La captura es un formulario de página: con error vuelve con 422 y lo escrito (`responder` con plantilla); por fetch
o htmx responde lo de siempre. Mientras se escribe, captura.js manda el formulario a `calcular` y pinta lo que
devuelve: importes por renglón, el bloque de totales ya armado y las direcciones del cliente. El navegador no suma
nada (docs/dominio.md: montos en una sola función de Python).

Guardar y entregar van por el ejecutor (`ventas.crear`, `ventas.editar`, `ventas.registrar_entrega`,
`ventas.revertir_entrega`); el recálculo es lectura y sigue llamando a servicios.vista_previa.
"""

from django.core.exceptions import ValidationError
from django.db.models import Model
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, render
from django.template.loader import render_to_string
from django.urls import NoReverseMatch, reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from djangom import acciones, permisos
from djangom.contactos.models import Contacto
from djangom.documentos.forms import MotivoForm, renglones, repartir
from djangom.documentos.vistas import totales as totales_html
from djangom.formato import dinero, numero_campo
from djangom.permisos import requiere
from djangom.web.vistas import MensajeDeError, errores_por_campo, es_htmx, id_entero, quiere_json, responder

from . import inventario, servicios
from .forms import EntregaForm, VentaForm, filas_de, inicial_de, partidas_formset
from .models import Entrega, Estado, Venta
from .vistas import url_detalle, validacion_de

# Campos de texto del encabezado: su vacío es texto vacío; en los de opción, vacío es «sin elegir» (null).
TEXTOS = {"notas", "notas_internas"}

PLANTILLA = "djangom/ventas/captura.html"


def _url_buscar() -> str:
    """El JSON de búsqueda del catálogo, si el proyecto incluyó sus URLs; sin él, la captura busca por código exacto."""
    try:
        return reverse("djangom_catalogo:buscar")
    except NoReverseMatch:
        return ""


def previa(venta: Venta, form: VentaForm, formset) -> dict:
    """Lo que la captura pinta sin guardar: {"renglones": {prefijo: {...}}, "totales": html, "error": texto}.

    Corre la misma preparación y el mismo cálculo que guardar (servicios.vista_previa). Un renglón con error se pinta
    con su error y sin importe, y los totales salen de los demás.
    """
    form.is_valid()
    formset.is_valid()
    filas = filas_de(formset)
    error_general = ""
    preparadas, documento = [], None
    for _ in range(2):
        try:
            preparadas, documento = servicios.vista_previa(venta, [d for _, d in filas])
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
            "importe": dinero(p.importe, venta.moneda) if p is not None else "—",
            "sugerido": numero_campo(p.precio_unitario, 2) if p is not None else "",
            "unidad": p.unidad_texto if p is not None else "",
            "errores": [str(e) for lista in f.errors.values() for e in lista],
        }
    return {"renglones": por_prefijo, "totales": totales_html(venta, documento, error_general), "error": error_general}


def _con_unidad(info: dict, form) -> dict:
    """La unidad del renglón: la que calculó el servidor o, en un renglón que no se pudo calcular, la guardada."""
    return {**info, "unidad": info.get("unidad") or form.initial.get("unidad", "")}


def _clientes(request):
    return permisos.visibles(request.user, Contacto.objects.filter(activo=True, es_cliente=True))


def _pagina(request, venta, form, formset, *, status=200, vista=None):
    vista = vista or previa(venta, form, formset)
    contexto = {
        "filas": [(f, _con_unidad(vista["renglones"].get(f.prefix, {}), f)) for f in formset.forms],
        "venta": venta if venta.pk else None,
        "form": form,
        "formset": formset,
        "titulo": f"Editar {venta.titulo}" if venta.pk else "Nueva cotización",
        "url_calcular": reverse("djangom_ventas:calcular"),
        "url_buscar": _url_buscar(),
        "previa": vista,
        "hay_clientes": _clientes(request).exists() or bool(venta.cliente_id),
    }
    return render(request, PLANTILLA, contexto, status=status)


def _mensaje_de_error(form, formset) -> MensajeDeError:
    """Primer error legible y todos los errores por campo (encabezado y partidas), para el JSON de `responder`."""
    errores = errores_por_campo(form)
    for f in formset.forms:
        errores.update(errores_por_campo(f))
    if formset.non_form_errors():
        errores.setdefault("__all__", []).extend(formset.non_form_errors())
    primero = next((m for lista in errores.values() for m in lista), "Revisa los datos.")
    mensaje = MensajeDeError(f"Revisa los datos: {primero}" if len(errores) > 1 else str(primero))
    mensaje.errores = errores
    return mensaje


def _captura(request, venta: Venta):
    nueva = venta.pk is None
    if request.method != "POST":
        if nueva:
            inicial = {"fecha": timezone.localdate(), "vendedor": request.user.pk}
            cliente_id = id_entero(request.GET.get("cliente") or "")
            if cliente_id and _clientes(request).filter(pk=cliente_id).exists():
                inicial["cliente"] = cliente_id
            form = VentaForm(initial=inicial, instance=venta, usuario=request.user)
            formset = partidas_formset(initial=[{"cantidad": 1, "ORDER": 1}])
        else:
            form = VentaForm(instance=venta, usuario=request.user)
            formset = partidas_formset(initial=inicial_de(venta))
        return _pagina(request, venta, form, formset, vista=_previa_guardada(venta) if not nueva else None)
    form = VentaForm(request.POST, instance=venta, usuario=request.user)
    formset = partidas_formset(request.POST)
    datos_validos = form.is_valid() and formset.is_valid()
    filas = filas_de(formset) if formset.is_valid() else []
    if datos_validos and not any(f.errors for f in renglones(formset)):
        entrada = {**_entrada_de(form.datos()), "partidas": [_partida_de(d) for _, d in filas]}
        if nueva:
            nombre, entrada["token"] = "ventas.crear", form.cleaned_data.get("token")
        else:
            nombre, entrada["id"] = "ventas.editar", venta.pk
        try:
            guardada = acciones.ejecutar(nombre, request.user, entrada).valor
        except acciones.ErrorDeAccion as error:
            repartir(validacion_de(error), form, filas)
        else:
            mensaje = f"Se guardó la cotización {guardada.folio}." if nueva else "Se guardaron los cambios."
            destino = url_detalle(guardada)
            return responder(request, destino, mensaje, datos={"id": guardada.pk, "url": destino})
    defecto = reverse("djangom_ventas:listado") if nueva else url_detalle(venta)
    if es_htmx(request) or quiere_json(request):
        return responder(request, defecto, _mensaje_de_error(form, formset), ok=False)
    return _pagina(request, venta, form, formset, status=422)


def _entrada_de(datos: dict) -> dict:
    """El encabezado del formulario para la acción: los objetos viajan por id y «sin elegir» es null."""
    return {
        campo: valor.pk if isinstance(valor, Model) else (valor if valor != "" or campo in TEXTOS else None)
        for campo, valor in datos.items()
    }


def _partida_de(d) -> dict:
    return {
        "id": d.id, "producto": d.producto.pk if d.producto is not None else None, "descripcion": d.descripcion,
        "cantidad": d.cantidad, "precio_unitario": d.precio_unitario, "descuento_porcentaje": d.descuento_porcentaje,
    }  # fmt: skip


def _previa_guardada(venta: Venta) -> dict:
    """La vista previa de un borrador recién abierto: sus importes guardados, sin recalcular."""
    partidas = list(venta.partidas.all())
    por_prefijo = {
        f"partidas-{i}": {
            "importe": dinero(p.importe, venta.moneda),
            "sugerido": "",
            "unidad": p.unidad_texto,
            "errores": [],
        }
        for i, p in enumerate(partidas)
    }
    totales = totales_html(venta, servicios.calculo(partidas, venta.moneda, venta=venta))
    return {"renglones": por_prefijo, "totales": totales, "error": ""}


@requiere("ventas.editar")
def nueva(request):
    return _captura(request, Venta())


@requiere("ventas.editar")
def editar(request, pk):
    venta = permisos.obtener(request.user, Venta, pk=pk)
    if not venta.editable:
        return responder(
            request,
            url_detalle(venta),
            f"Solo se edita un borrador; está {venta.get_estado_display().lower()}.",
            ok=False,
        )
    return _captura(request, venta)


@require_POST
@requiere("ventas.editar")
def calcular(request):
    """Recálculo de la captura (JSON): {"ok", "renglones": {prefijo: {importe, sugerido, unidad, errores}},
    "totales": html, "direcciones": html de las <option> del cliente elegido, "error"}. No guarda nada."""
    pk = id_entero(request.POST.get("venta") or "")
    venta = permisos.obtener(request.user, Venta, pk=pk) if pk else Venta()
    if venta.pk and not venta.editable:
        return JsonResponse({"ok": False, "error": "Esta venta ya no es un borrador: recarga la página."}, status=409)
    form = VentaForm(request.POST, instance=venta, usuario=request.user)
    formset = partidas_formset(request.POST)
    resultado = previa(venta, form, formset)
    opciones = render_to_string("djangom/ventas/_direcciones.html", {"campo": form["direccion_entrega"]})
    return JsonResponse({"ok": True, **resultado, "direcciones": opciones})


def _venta_del_usuario(request, pk) -> Venta:
    return permisos.obtener(request.user, Venta.objects.select_related("cliente"), pk=pk)


@requiere("ventas.editar")
def entrega(request, pk):
    """Registrar lo que sale ahora: cada partida pendiente con su cantidad (lo pendiente de inicio)."""
    venta = _venta_del_usuario(request, pk)
    if venta.estado not in (Estado.ACEPTADA, Estado.ENTREGA_PARCIAL):
        return responder(request, url_detalle(venta), "Solo un pedido por entregar recibe entregas.", ok=False)
    pendientes = servicios.pendientes(venta)
    form = EntregaForm(
        request.POST or None, venta=venta, pendientes=pendientes, initial={"fecha": timezone.localdate()}
    )
    if request.method == "POST" and form.is_valid():
        entrada = {
            "id": venta.pk, "fecha": form.cleaned_data["fecha"], "notas": form.cleaned_data["notas"],
            "almacen": form.cleaned_data.get("almacen"),
            "partidas": [{"partida": pk, "cantidad": c} for pk, c in form.cantidades().items() if c is not None],
        }  # fmt: skip
        try:
            hecha = acciones.ejecutar("ventas.registrar_entrega", request.user, entrada).valor
        except acciones.ErrorDeAccion as error:
            error = validacion_de(error)
            if hasattr(error, "error_dict"):
                for campo, mensajes in error.message_dict.items():
                    form.add_error(campo if campo in form.fields else None, mensajes)
            else:
                form.add_error(None, error)
        else:
            return responder(request, url_detalle(venta), f"Se registró la entrega {hecha.numero}.", ancla="entregas")
    contexto = {"venta": venta, "form": form, "con_inventario": inventario.activo()}
    if request.method == "POST":
        return responder(request, url_detalle(venta), _mensaje_entrega(form), ok=False, form=form,
                         plantilla="djangom/ventas/entrega.html", contexto=contexto)  # fmt: skip
    return render(request, "djangom/ventas/entrega.html", contexto)


def _mensaje_entrega(form) -> str:
    for campo, errores in form.errors.items():
        etiqueta = form.fields[campo].label if campo in form.fields else ""
        return f"{etiqueta}: {errores[0]}" if etiqueta else str(errores[0])
    return "Revisa los datos."


@require_POST
@requiere("ventas.editar")
def revertir_entrega(request, pk):
    visibles = permisos.visibles(request.user, Venta)
    hecha = get_object_or_404(Entrega.objects.select_related("venta").filter(venta__in=visibles), pk=pk)
    form = MotivoForm(request.POST, prefix="revertir")
    motivo = form.cleaned_data["motivo"] if form.is_valid() else ""
    try:
        acciones.ejecutar("ventas.revertir_entrega", request.user, {"id": hecha.pk, "motivo": motivo})
    except acciones.ErrorDeAccion as error:
        mensaje = validacion_de(error).messages[0]
        return responder(request, url_detalle(hecha.venta), mensaje, ok=False, ancla="entregas")
    return responder(request, url_detalle(hecha.venta), f"Se revirtió la entrega {hecha.numero}.", ancla="entregas")
