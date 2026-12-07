"""Pantalla del asistente: historial a un lado, la conversación y el campo para escribir.

Todo lo que escribe pasa por el ejecutor (`asistente.enviar`, `.reanudar`, `.borrar`, `acciones.aprobar_confirmacion`).
Sin JS, cada POST redirige a la conversación; con `asistente.js` (cabecera `X-Requested-With: fetch`) responde JSON con
el HTML de los mensajes nuevos, para pegarlos sin recargar.
"""

import json

from django.contrib import messages
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.template.loader import render_to_string
from django.urls import reverse
from django.views.decorators.http import require_POST

from djangom import acciones, permisos
from djangom.permisos import requiere
from djangom.web.vistas import id_entero

from . import servicios
from .models import Mensaje, Rol

PARCIAL = "djangom/asistente/_mensaje.html"


def _texto(error: acciones.ErrorDeAccion) -> str:
    detalle = "; ".join(e["mensaje"] for e in error.errores)
    return f"{error.mensaje} {detalle}".strip() if detalle and detalle not in error.mensaje else error.mensaje


def _json(valor) -> str:
    return json.dumps(valor, ensure_ascii=False, indent=2, default=str)


def _vista(mensaje: Mensaje, conversacion_id: int, puede_editar: bool) -> dict:
    pasos = []
    for paso in mensaje.pasos:
        salida = paso.get("salida")
        pendiente = paso.get("estado") == "confirmacion" and not paso.get("extra", {}).get("reanudada")
        pasos.append({
            "accion": paso.get("accion") or paso.get("herramienta"),
            "estado": paso.get("estado"),
            "entrada_json": _json(paso.get("entrada")),
            "salida_json": _json(salida),
            "error": salida.get("mensaje", "") if isinstance(salida, dict) and paso.get("estado") != "ok" else "",
            "confirmacion": paso.get("confirmacion"),
            "aprobable": pendiente and puede_editar,
        })  # fmt: skip
    return {"m": mensaje, "pasos": pasos, "conversacion_id": conversacion_id}


def _pagina(request, conversacion=None, status=200):
    lista = acciones.ejecutar("asistente.conversaciones", request.user).salida["conversaciones"]
    puede_editar = permisos.puede(request.user, "asistente.editar")
    mensajes = []
    if conversacion is not None:
        mensajes = [_vista(m, conversacion.pk, puede_editar) for m in conversacion.mensajes.all()]
    contexto = {"conversaciones": lista, "conversacion": conversacion, "mensajes": mensajes,
                "puede_editar": puede_editar}  # fmt: skip
    return render(request, "djangom/asistente/chat.html", contexto, status=status)


@requiere("asistente.ver")
def inicio(request):
    return _pagina(request)


@requiere("asistente.ver")
def conversacion(request, pk):
    c = servicios.visibles(request.user).filter(pk=pk).first()
    if c is None:
        return _pagina(request, status=404)
    return _pagina(request, c)


def _es_fetch(request) -> bool:
    return request.headers.get("X-Requested-With") == "fetch"


def _responder(request, conversacion_id: int, desde: int):
    """Los mensajes de `desde` en adelante: el de la persona (o la nota de aprobación) y la respuesta, si ya está."""
    url = reverse("djangom_asistente:conversacion", args=[conversacion_id])
    if not _es_fetch(request):
        return redirect(url)
    puede_editar = permisos.puede(request.user, "asistente.editar")
    nuevos = list(Mensaje.objects.filter(conversacion_id=conversacion_id, pk__gte=desde))
    html = "".join(render_to_string(PARCIAL, _vista(m, conversacion_id, puede_editar), request) for m in nuevos)
    pendiente = not any(m.rol == Rol.ASISTENTE for m in nuevos)
    return JsonResponse({"conversacion": conversacion_id, "url": url, "html": html, "pendiente": pendiente})


def _fallo(request, error: acciones.ErrorDeAccion, volver: str):
    if _es_fetch(request):
        return JsonResponse({"error": _texto(error)}, status=422)
    messages.error(request, _texto(error))
    return redirect(volver)


@require_POST
@requiere("asistente.editar")
def enviar(request):
    datos = {"texto": request.POST.get("texto", "")}
    actual = id_entero(request.POST.get("conversacion", ""))
    if actual:
        datos["conversacion_id"] = actual
    volver = reverse("djangom_asistente:conversacion", args=[actual]) if actual else reverse("djangom_asistente:inicio")
    try:
        salida = acciones.ejecutar("asistente.enviar", request.user, datos).salida
    except acciones.ErrorDeAccion as error:
        return _fallo(request, error, volver)
    return _responder(request, salida["conversacion"], salida["mensaje"])


@require_POST
@requiere("asistente.editar")
def aprobar(request, pk, confirmacion):
    volver = reverse("djangom_asistente:conversacion", args=[pk])
    if servicios.visibles(request.user).filter(pk=pk).first() is None:
        return _fallo(request, acciones.NoEncontrado(f"No se encontró la conversación {pk}."), volver)
    try:
        acciones.ejecutar("acciones.aprobar_confirmacion", request.user, {"id": confirmacion})
        salida = acciones.ejecutar(
            "asistente.reanudar", request.user, {"conversacion_id": pk, "confirmacion_id": confirmacion}
        ).salida
    except acciones.ErrorDeAccion as error:
        return _fallo(request, error, volver)
    return _responder(request, pk, salida["mensaje"])


@require_POST
@requiere("asistente.editar")
def borrar(request, pk):
    try:
        acciones.ejecutar("asistente.borrar", request.user, {"id": pk})
    except acciones.ErrorDeAccion as error:
        messages.error(request, _texto(error))
    else:
        messages.success(request, "Conversación borrada.")
    return redirect(reverse("djangom_asistente:inicio"))
