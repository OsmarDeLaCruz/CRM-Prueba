"""El chat de djangom.asistente dentro de Reportes, con dos revisiones de COEBSA delante de cada vista.

Mismos nombres que `djangom.asistente.urls` (`app_name` «djangom_asistente»): sus plantillas los usan. Cada vista pide
además «reportes.ver» (el asistente vive dentro de Reportes) y, sin ANTHROPIC_API_KEY, contesta la página «no está
configurado» sin tocar la API ni guardar el mensaje: en djangoM, enviar guarda el turno y solo después falla.
"""

from functools import wraps

from django.shortcuts import render
from django.urls import path
from djangom import permisos
from djangom.asistente import vistas
from djangom.conf import ajuste
from djangom.permisos import requiere

app_name = "djangom_asistente"


def configurado() -> bool:
    return bool((ajuste("ANTHROPIC_API_KEY", "") or "").strip())


def _de_coebsa(vista):
    @wraps(vista)
    @requiere("asistente.ver")
    def envuelta(request, *args, **kwargs):
        if not permisos.puede(request.user, "reportes.ver"):
            return permisos.sin_permiso(request, modulo="reportes")
        if not configurado():
            return render(request, "reportes/asistente_sin_llave.html", status=503)
        return vista(request, *args, **kwargs)

    return envuelta


urlpatterns = [
    path("", _de_coebsa(vistas.inicio), name="inicio"),
    path("enviar/", _de_coebsa(vistas.enviar), name="enviar"),
    path("<int:pk>/", _de_coebsa(vistas.conversacion), name="conversacion"),
    path("<int:pk>/aprobar/<int:confirmacion>/", _de_coebsa(vistas.aprobar), name="aprobar"),
    path("<int:pk>/borrar/", _de_coebsa(vistas.borrar), name="borrar"),
]
