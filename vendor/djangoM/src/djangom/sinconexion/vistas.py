"""Vistas de la PWA: manifiesto, service worker, página «sin señal», lista del día y pendientes."""

import json

from django.contrib.auth.decorators import login_not_required, login_required
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.template.loader import render_to_string
from django.views.decorators.http import require_GET

from djangom.ui import plantilla_base
from djangom.web.middleware import respuesta_sin_sesion

from . import ajustes


@login_not_required
@require_GET
def manifiesto(request):
    cuerpo = json.dumps(ajustes.manifiesto(), ensure_ascii=False)
    respuesta = HttpResponse(cuerpo, content_type="application/manifest+json")
    respuesta["Cache-Control"] = "no-cache"
    return respuesta


@login_not_required
@require_GET
def service_worker(request):
    """El SW desde una vista: así su alcance puede ser `SINCONEXION_ALCANCE` (por defecto todo el sitio) aunque viva
    bajo /sinconexion/, y su versión sale de los ajustes. no-cache: el navegador revisa si hay versión nueva."""
    cuerpo = render_to_string(
        "djangom/sinconexion/sw.js", {"config": json.dumps(ajustes.configuracion_sw(), ensure_ascii=False)}
    )
    respuesta = HttpResponse(cuerpo, content_type="text/javascript; charset=utf-8")
    respuesta["Service-Worker-Allowed"] = ajustes.alcance()
    respuesta["Cache-Control"] = "no-cache"
    return respuesta


@login_not_required
@require_GET
def sin_senal(request):
    """Lo que ve una navegación sin red a una página que no está guardada. No depende de la sesión: es del cascarón."""
    return render(request, "djangom/sinconexion/sin_senal.html", {"nombre": ajustes.nombre()})


@require_GET
def dia(request):
    """Las páginas que el CRM declara para quien pregunta («descargar mi día»)."""
    if not request.user.is_authenticated:
        return respuesta_sin_sesion(request)
    respuesta = JsonResponse({"urls": ajustes.paginas(request.user)})
    respuesta["Cache-Control"] = "no-store"
    return respuesta


@login_required
@require_GET
def pendientes(request):
    return render(request, "djangom/sinconexion/pendientes.html", {"plantilla_base": plantilla_base()})
