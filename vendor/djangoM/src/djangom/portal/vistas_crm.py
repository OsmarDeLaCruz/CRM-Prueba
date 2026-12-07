"""Pantallas de referencia del personal. Las escrituras van por `acciones.ejecutar`; lo ajeno da 404 por el alcance."""

from django.http import Http404
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST, require_safe

from djangom import acciones, permisos
from djangom.adjuntos.servicios import adjuntos_de
from djangom.conf import ajuste
from djangom.web.vistas import paginar, responder

from . import consultas
from .apps import MODULO
from .models import Acceso, CuentaPortal, EstadoSolicitud, EstatusRevision, RevisionDocumento, Solicitud

VER = f"{MODULO}.ver"
EDITAR = f"{MODULO}.editar"
POR_PAGINA = 50


def _contexto(**extra) -> dict:
    return {"plantilla_base": ajuste("PLANTILLA_BASE", "djangom/base.html"), **extra}


def _correr(request, nombre: str, datos: dict, destino: str, listo: str):
    try:
        acciones.ejecutar(nombre, request.user, datos)
    except acciones.ErrorDeAccion as error:
        return responder(request, destino, error.mensaje, ok=False)
    return responder(request, destino, listo)


@require_safe
@permisos.requiere(VER)
def cuentas(request):
    estado = request.GET.get("estado", "")
    activa = {"activas": True, "revocadas": False}.get(estado)
    pagina = paginar(request, consultas.cuentas(request.user, activa=activa), POR_PAGINA)
    return render(request, "djangom/portal/crm/cuentas.html", _contexto(pagina=pagina, estado=estado))


@require_POST
@permisos.requiere(EDITAR)
def invitar(request):
    datos = {"contacto": request.POST.get("contacto") or 0, "correo": request.POST.get("correo", ""),
             "nombre": request.POST.get("nombre", "")}  # fmt: skip
    destino = reverse("djangom_portal_crm:cuentas")
    return _correr(request, "portal.invitar", datos, destino, "Mandamos la invitación.")


@require_safe
@permisos.requiere(VER)
def cuenta(request, pk: int):
    objeto = permisos.obtener(request.user, CuentaPortal.objects.select_related("contacto"), pk=pk)
    archivos = adjuntos_de(objeto.contacto).filter(actual=True).select_related("visible_portal")
    contexto = _contexto(cuenta=objeto, archivos=archivos, accesos=Acceso.objects.filter(cuenta=objeto)[:50])
    return render(request, "djangom/portal/crm/cuenta.html", contexto)


def _accion_de_cuenta(request, pk: int, nombre: str, listo: str, **datos):
    objeto = permisos.obtener(request.user, CuentaPortal, pk=pk)
    destino = reverse("djangom_portal_crm:cuenta", args=[objeto.pk])
    return _correr(request, nombre, {"id": objeto.pk, **datos}, destino, listo)


@require_POST
@permisos.requiere(EDITAR)
def reenviar(request, pk: int):
    return _accion_de_cuenta(request, pk, "portal.reenviar_invitacion", "Mandamos otro enlace.")


@require_POST
@permisos.requiere(EDITAR)
def revocar(request, pk: int):
    motivo = request.POST.get("motivo", "")[:500]
    return _accion_de_cuenta(request, pk, "portal.revocar", "La cuenta quedó revocada.", motivo=motivo)


@require_POST
@permisos.requiere(EDITAR)
def reactivar(request, pk: int):
    return _accion_de_cuenta(request, pk, "portal.reactivar", "Mandamos una invitación nueva.")


@require_POST
@permisos.requiere(EDITAR)
def visible(request, pk: int):
    """Solo se publica desde la ficha de una cuenta que el usuario ve, y la acción revisa al dueño del archivo."""
    cuenta_pk = request.POST.get("cuenta", "")
    objeto = permisos.obtener(request.user, CuentaPortal, pk=int(cuenta_pk) if cuenta_pk.isdecimal() else 0)
    adjunto = adjuntos_de(objeto.contacto).filter(pk=pk).first()
    if adjunto is None:
        raise Http404("Adjunto no encontrado")
    nombre = "portal.marcar_visible" if request.POST.get("visible") == "1" else "portal.quitar_visible"
    destino = reverse("djangom_portal_crm:cuenta", args=[objeto.pk])
    return _correr(request, nombre, {"id": adjunto.pk}, destino, "Listo.")


@require_safe
@permisos.requiere(VER)
def documentos(request):
    estatus = request.GET.get("estatus", "")
    estatus = estatus if estatus in EstatusRevision.values else ""
    pagina = paginar(request, consultas.documentos(request.user, estatus=estatus), POR_PAGINA)
    contexto = _contexto(pagina=pagina, estatus=estatus, opciones=EstatusRevision.choices)
    return render(request, "djangom/portal/crm/documentos.html", contexto)


@require_POST
@permisos.requiere(EDITAR)
def revisar(request, pk: int):
    objeto = permisos.obtener(request.user, RevisionDocumento, pk=pk)
    datos = {"id": objeto.pk, "estatus": request.POST.get("estatus", ""), "motivo": request.POST.get("motivo", "")[:2000]}
    return _correr(request, "portal.revisar_documento", datos, reverse("djangom_portal_crm:documentos"), "Revisión guardada.")


@require_safe
@permisos.requiere(VER)
def solicitudes(request):
    estado = request.GET.get("estado", "")
    estado = estado if estado in EstadoSolicitud.values else ""
    qs, periodo, aviso = consultas.solicitudes(request.user, request.GET, timezone.localdate(), estado=estado)
    contexto = _contexto(
        pagina=paginar(request, qs, POR_PAGINA), estado=estado, opciones=EstadoSolicitud.choices, periodo=periodo,
        aviso_periodo=aviso,
    )  # fmt: skip
    return render(request, "djangom/portal/crm/solicitudes.html", contexto)


@require_safe
@permisos.requiere(VER)
def solicitud(request, pk: int):
    objeto = permisos.obtener(request.user, Solicitud.objects.select_related("contacto", "cuenta"), pk=pk)
    contexto = _contexto(solicitud=objeto, opciones=[c for c in EstadoSolicitud.choices if c[0] != EstadoSolicitud.NUEVA])
    return render(request, "djangom/portal/crm/solicitud.html", contexto)


@require_POST
@permisos.requiere(EDITAR)
def atender(request, pk: int):
    objeto = permisos.obtener(request.user, Solicitud, pk=pk)
    datos = {"id": objeto.pk, "estado": request.POST.get("estado", ""), "respuesta": request.POST.get("respuesta", "")[:5000]}
    destino = reverse("djangom_portal_crm:solicitud", args=[objeto.pk])
    return _correr(request, "portal.atender_solicitud", datos, destino, "Solicitud actualizada.")
