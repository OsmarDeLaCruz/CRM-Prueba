"""Captura de la orden de compra (alta y edición del borrador con su ficha COEBSA) y registro de recepciones.

Usa la captura de djangom.documentos (captura.js, _partida.html) y su recálculo en el servidor (`previa` de
djangom.compras): el navegador no suma nada. Guardar va por abasto.servicios.guardar_oc; recibir, por recibir_oc.
"""

from django.core.exceptions import ValidationError
from django.http import JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST
from djangom import permisos
from djangom.catalogo.models import Producto
from djangom.compras import servicios as compras
from djangom.compras.forms import filas_de
from djangom.compras.models import Estado, OrdenCompra
from djangom.compras.vistas import productos_con_costo
from djangom.compras.vistas_captura import _previa_guardada
from djangom.compras.vistas_captura import previa as previa_djangom
from djangom.documentos.forms import renglones, repartir
from djangom.permisos import requiere
from djangom.web.vistas import id_entero, responder

from nucleo import roles
from nucleo.alcance import ve_costos_de_compra
from nucleo.empresa import empresa_por_defecto
from nucleo.models import RazonSocial

from . import servicios
from .forms_compras import (
    FichaOrdenForm,
    OrdenForm,
    RecepcionCoebsaForm,
    inicial_con_entregas,
    partidas_orden_formset,
)
from .models import FichaOrdenCompra
from .vistas_ordenes import _orden, acciones_de


def _puede_crear(usuario) -> bool:
    return roles.puede_accion(usuario, "ordenes_compra", "crear")


def _formset_enviado(request, orden):
    """Los renglones que llegaron; en una orden nueva, con el descuento fijo del proveedor elegido."""
    fijo = None if orden.pk else servicios.descuento_fijo_de(id_entero(request.POST.get("proveedor") or ""))
    return partidas_orden_formset(request.POST, descuento_fijo=fijo)


def previa(orden, form, formset):
    """La de djangoM con los costos en blanco ya llenos, para que coincida con lo que guarda guardar_oc. djangoM vuelve a
    leer los renglones de `cleaned_data`: `is_valid` no limpia dos veces."""
    form.is_valid()
    formset.is_valid()
    filas = filas_de(formset)
    # La razón social de una orden nueva viene en el POST pero en el otro formulario, el de la ficha.
    razon = servicios.razon_de_orden(orden) or RazonSocial.objects.filter(pk=id_entero(form.data.get("razon_social") or "")).first()
    servicios.llenar_costos_en_blanco([d for _, d in filas], orden.moneda, razon)
    for f, d in filas:
        f.cleaned_data["precio_unitario"] = d.costo_unitario
    return previa_djangom(orden, form, formset)


def _pagina(request, orden, form, ficha_form, formset, *, status=200, vista=None):
    vista = vista or previa(orden, form, formset)
    filas = []
    for f in formset.forms:
        info = vista["renglones"].get(f.prefix, {})
        filas.append((f, {**info, "unidad": info.get("unidad") or f.initial.get("unidad", "")}))
    firmada = orden.pk and (orden.coebsa.primera_firma_id or orden.coebsa.autorizada_en)
    return render(request, "abasto/compras/orden_form.html", {
        "orden": orden if orden.pk else None, "form": form, "ficha_form": ficha_form, "formset": formset,
        "filas": filas, "previa": vista, "firmada": firmada, "descuentos": servicios.descuentos_fijos(),
        "sin_costo": list(servicios.partidas_sin_costo(orden)) if orden.pk else [],
        "titulo": f"Editar la orden de compra {orden.folio}" if orden.pk else "Nueva orden de compra",
        "url_calcular": reverse("compras:orden_calcular"), "url_buscar": reverse("compras:orden_productos"),
    }, status=status)  # fmt: skip


def _captura(request, orden: OrdenCompra):
    nueva = orden.pk is None
    ficha = orden.coebsa if not nueva else FichaOrdenCompra()
    if request.method != "POST":
        if nueva:
            form = OrdenForm(initial={"fecha": timezone.localdate()}, instance=orden)
            ficha_form = FichaOrdenForm(initial={"razon_social": empresa_por_defecto(request)}, instance=ficha)
            formset = partidas_orden_formset(initial=[{"cantidad": 1, "ORDER": 1}])
            return _pagina(request, orden, form, ficha_form, formset)
        form = OrdenForm(instance=orden)
        ficha_form = FichaOrdenForm(instance=ficha, editar=True)
        formset = partidas_orden_formset(initial=inicial_con_entregas(orden))
        return _pagina(request, orden, form, ficha_form, formset, vista=_previa_guardada(orden))
    form = OrdenForm(request.POST, instance=orden)
    ficha_form = FichaOrdenForm(request.POST, instance=ficha, editar=not nueva)
    formset = _formset_enviado(request, orden)
    validos = form.is_valid() & ficha_form.is_valid() & formset.is_valid()
    filas = filas_de(formset) if formset.is_valid() else []
    if validos and not any(f.errors for f in renglones(formset)):
        if not filas:
            form.add_error(None, "Agrega al menos una partida.")
        else:
            try:
                guardada = servicios.guardar_oc(
                    None if nueva else orden, request.user, form.datos(), [d for _, d in filas], ficha_form.datos(),
                    token=form.cleaned_data.get("token"),
                    entregas=[f.cleaned_data.get("tiempo_entrega", "") for f, _ in filas],
                )  # fmt: skip
            except ValidationError as error:
                if hasattr(error, "error_dict") and set(error.message_dict) & set(ficha_form.fields):
                    for campo, mensajes in error.message_dict.items():
                        ficha_form.add_error(campo if campo in ficha_form.fields else None, mensajes)
                else:
                    repartir(error, form, filas)
            else:
                url = reverse("compras:orden_detalle", args=[guardada.pk])
                texto = (
                    f"Orden de compra {guardada.folio} guardada en borrador." if nueva else "Se guardaron los cambios."
                )
                return responder(request, url, texto)
    return _pagina(request, orden, form, ficha_form, formset, status=422)


@requiere("ordenes_compra.ver")
def nueva(request):
    if not _puede_crear(request.user):
        return permisos.sin_permiso(request, modulo="ordenes_compra")
    return _captura(request, OrdenCompra())


@requiere("ordenes_compra.ver")
def editar(request, pk):
    orden = _orden(request.user, pk)
    if not _puede_crear(request.user):
        return permisos.sin_permiso(request, modulo="ordenes_compra")
    if orden.estado != Estado.BORRADOR:
        url = reverse("compras:orden_detalle", args=[orden.pk])
        return responder(request, url, "Esta orden ya fue enviada y no se puede editar.", ok=False)
    return _captura(request, orden)


@require_POST
@requiere("ordenes_compra.ver")
def calcular(request):
    """El recálculo de la captura (mismo JSON que djangom.compras): no guarda nada."""
    if not _puede_crear(request.user):
        return JsonResponse({"ok": False, "error": "Sin permiso."}, status=403)
    pk = id_entero(request.POST.get("orden") or "")
    orden = _orden(request.user, pk) if pk else OrdenCompra()
    if orden.pk and orden.estado != Estado.BORRADOR:
        return JsonResponse({"ok": False, "error": "Esta orden ya no es un borrador: recarga la página."}, status=409)
    form = OrdenForm(request.POST, instance=orden)
    return JsonResponse({"ok": True, **previa(orden, form, _formset_enviado(request, orden))})


@requiere("ordenes_compra.ver")
def buscar_producto(request):
    if not _puede_crear(request.user):
        return JsonResponse({"resultados": []}, status=403)
    consulta = (request.GET.get("q") or "").strip()[:120]
    if not consulta:
        return JsonResponse({"resultados": []})
    resultados, mas = productos_con_costo(consulta)
    costos = servicios.costos_para_orden(Producto.objects.filter(pk__in=[r["id"] for r in resultados]))
    for r in resultados:
        if costos[r["id"]]:
            r["precio"] = r["costo"] = f"{costos[r['id']]}"
            r["sin_precio"] = False
    return JsonResponse({"resultados": resultados, "mas": mas})


@requiere("ordenes_compra.ver")
def recibir(request, pk):
    """Lo que llegó: cada partida pendiente con su cantidad (lo pendiente de inicio), guía, medio y factura."""
    orden = _orden(request.user, pk)
    url = reverse("compras:orden_detalle", args=[orden.pk])
    if not acciones_de(request.user, orden)["recibir"]:
        return responder(request, url, "No puedes registrar recepciones de esta orden.", ok=False)
    ver_costos = ve_costos_de_compra(request.user)
    form = RecepcionCoebsaForm(request.POST or None, orden=orden, pendientes=compras.pendientes(orden),
                               ver_costos=ver_costos, initial={"fecha": timezone.localdate()})  # fmt: skip
    if request.method == "POST" and form.is_valid():
        d = form.cleaned_data
        cantidades = {k: v for k, v in form.cantidades().items() if v}
        try:
            if not cantidades:
                raise ValidationError("Captura al menos una cantidad recibida.")
            servicios.recibir_oc(orden, request.user, cantidades, fecha=d["fecha"], notas=d["notas"],
                                 factura=d["factura"], folio_fiscal=d["folio_fiscal"], folio_guia=d["folio_guia"],
                                 medio=d["medio"], costos=form.costos(),
                                 factura_registrada=d.get("factura_registrada"))  # fmt: skip
        except ValidationError as error:
            if hasattr(error, "error_dict"):
                for campo, mensajes in error.message_dict.items():
                    form.add_error(campo if campo in form.fields else None, mensajes)
            else:
                form.add_error(None, error)
        else:
            orden.refresh_from_db()
            completa = orden.estado == Estado.RECIBIDA
            texto = ("Recepción completa. El material entró a inventario." if completa
                     else "Recepción parcial registrada. La orden queda con saldo pendiente.")  # fmt: skip
            return responder(request, url, texto, ancla="recepciones")
    return render(request, "abasto/compras/orden_recibir.html", {"orden": orden, "form": form, "ver_costos": ver_costos},
                  status=422 if form.is_bound else 200)  # fmt: skip
