"""Pantalla «Conexiones de agentes»: lo que la persona autorizó a Claude o ChatGPT, y revocarlo. Por el ejecutor."""

from datetime import datetime

from django.contrib import messages
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from djangom import acciones, permisos
from djangom.permisos import requiere


def _fecha(iso):
    return timezone.localtime(datetime.fromisoformat(iso)).strftime("%Y-%m-%d %H:%M") if iso else ""


@requiere("agentes.ver")
def conexiones(request):
    listado = acciones.ejecutar("mcp.conexiones", request.user, {"inactivas": True}).salida
    for c in listado["conexiones"]:
        c["creada_texto"], c["ultimo_uso_texto"] = _fecha(c["creada"]), _fecha(c["ultimo_uso"])
        c["ver"] = [p.removesuffix(".*") for p in c["alcance"].get("ver", [])]
        c["mover"] = [p.removesuffix(".*") for p in c["alcance"].get("mover", [])]
    contexto = {**listado, "puede_editar": permisos.puede(request.user, "agentes.editar")}
    return render(request, "djangom/mcp/conexiones.html", contexto)


@require_POST
@requiere("agentes.editar")
def revocar(request, pk):
    try:
        acciones.ejecutar("mcp.revocar_conexion", request.user, {"id": pk})
    except acciones.ErrorDeAccion as error:
        messages.error(request, error.mensaje)
    else:
        messages.success(request, "Conexión revocada: el agente ya no puede entrar.")
    return redirect(reverse("djangom_mcp_crm:conexiones"))
