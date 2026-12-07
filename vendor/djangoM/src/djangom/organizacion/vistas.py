"""Pantallas de referencia de djangom.organizacion. Escriben por el ejecutor, el mismo camino de un agente."""

from django.contrib.auth import get_user_model
from django.core.exceptions import NON_FIELD_ERRORS
from django.http import Http404
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from djangom import acciones, permisos
from djangom.permisos import requiere
from djangom.web.vistas import id_entero, responder

from .activa import SESION, activa, opciones_de
from .forms import OrganizacionForm
from .models import Membresia, Organizacion


def _detalle(pk) -> str:
    return reverse("djangom_organizacion:detalle", args=[pk])


@requiere("organizacion.ver")
def listado(request):
    return render(request, "djangom/organizacion/listado.html", {
        "organizaciones": permisos.visibles(request.user, Organizacion),
        "activa": activa(),
        "puede_administrar": permisos.puede(request.user, "organizacion.administrar"),
    })  # fmt: skip


@requiere("organizacion.ver")
def detalle(request, pk):
    organizacion = permisos.obtener(request.user, Organizacion, pk=pk)
    return render(request, "djangom/organizacion/detalle.html", {
        "organizacion": organizacion,
        "miembros": Membresia.objects.filter(organizacion=organizacion).select_related("usuario")[:200],
        "usuarios": get_user_model()._default_manager.filter(is_active=True).order_by("pk")[:200],
        "puede_administrar": permisos.puede(request.user, "organizacion.administrar"),
    })  # fmt: skip


def _guardar(request, form, nombre: str, extra: dict):
    """El Hecho de la acción, o None con el error ya puesto en el formulario."""
    try:
        return acciones.ejecutar(nombre, request.user, {**extra, **form.datos()})
    except acciones.ErrorDeAccion as error:
        for detalle_error in error.errores or [{"campo": "", "mensaje": error.mensaje}]:
            campo = detalle_error["campo"]
            form.add_error(campo if campo in form.fields else NON_FIELD_ERRORS, detalle_error["mensaje"])
        return None


@requiere("organizacion.administrar")
def nueva(request):
    form = OrganizacionForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        hecho = _guardar(request, form, "organizacion.crear", {})
        if hecho is not None:
            return redirect(_detalle(hecho.salida["id"]))
    return render(request, "djangom/organizacion/formulario.html", {"form": form, "organizacion": None})


@requiere("organizacion.administrar")
def editar(request, pk):
    organizacion = permisos.obtener(request.user, Organizacion, pk=pk)
    form = OrganizacionForm(request.POST or None, request.FILES or None, instance=organizacion)
    if request.method == "POST" and form.is_valid():
        if _guardar(request, form, "organizacion.editar", {"id": pk}) is not None:
            return redirect(_detalle(pk))
    return render(request, "djangom/organizacion/formulario.html", {"form": form, "organizacion": organizacion})


def _escribir(request, pk, nombre: str, datos: dict, mensaje: str):
    try:
        acciones.ejecutar(nombre, request.user, datos)
    except acciones.NoEncontrado as error:
        raise Http404(error.mensaje) from None
    except acciones.ErrorDeAccion as error:
        return responder(request, _detalle(pk), error.mensaje, ok=False)
    return responder(request, _detalle(pk), mensaje)


@require_POST
@requiere("organizacion.administrar")
def cambiar_activo(request, pk):
    organizacion = permisos.obtener(request.user, Organizacion, pk=pk)
    nombre, mensaje = ("desactivar", "Desactivada.") if organizacion.activo else ("reactivar", "Reactivada.")
    return _escribir(request, pk, f"organizacion.{nombre}", {"id": pk}, mensaje)


@require_POST
@requiere("organizacion.administrar")
def miembros(request, pk):
    permisos.obtener(request.user, Organizacion, pk=pk)
    usuario = id_entero(request.POST.get("usuario") or "")
    if not usuario:
        return responder(request, _detalle(pk), "Elige un usuario.", ok=False)
    nombre, mensaje = (
        ("quitar_miembro", "Se quitó.") if request.POST.get("quitar") else ("agregar_miembro", "Se agregó.")
    )
    return _escribir(request, pk, f"organizacion.{nombre}", {"id": pk, "usuario": usuario}, mensaje)


@require_POST
@requiere("organizacion.administrar")
def huerfanos(request, pk):
    permisos.obtener(request.user, Organizacion, pk=pk)
    return _escribir(request, pk, "organizacion.asignar_huerfanos", {"id": pk}, "Documentos asignados.")


@require_POST
@requiere("organizacion.ver")
def elegir(request):
    """El selector: la acción revisa que se pueda usar y la vista la guarda en la sesión, que el servicio no tiene."""
    pk = id_entero(request.POST.get("organizacion") or "") or None
    defecto = reverse("djangom_organizacion:listado")
    if pk is not None and pk not in {o.pk for o in opciones_de(request.user)}:
        raise Http404("Organización no encontrada")
    try:
        acciones.ejecutar("organizacion.elegir", request.user, {"id": pk})
    except acciones.ErrorDeAccion as error:
        return responder(request, defecto, error.mensaje, ok=False)
    if pk is None:
        request.session.pop(SESION, None)
    else:
        request.session[SESION] = pk
    return responder(request, defecto, "Listo.")
