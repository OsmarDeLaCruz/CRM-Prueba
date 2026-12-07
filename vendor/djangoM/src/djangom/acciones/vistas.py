"""Pantallas de djangom.acciones (fase 2): mis tokens de agente y las confirmaciones pendientes.

Todo pasa por el ejecutor (`acciones.tokens`, `.crear_token`, `.revocar_token`, `.confirmaciones`,
`.aprobar_confirmacion`, `.rechazar_confirmacion`), como cualquier otra pantalla. El valor de un token nuevo se pinta
en la respuesta del POST, una sola vez y con `Cache-Control: no-store`: no pasa por la sesión, ni por un mensaje, ni
por una redirección.
"""

import json
from datetime import datetime

from django.contrib import messages
from django.contrib.auth import get_user_model
from django.shortcuts import redirect, render
from django.urls import reverse
from django.utils import timezone
from django.utils.cache import add_never_cache_headers
from django.views.decorators.http import require_POST

from djangom import acciones, permisos
from djangom.permisos import requiere
from djangom.web.vistas import id_entero

from .models import ViaDeToken
from .tokens import dias_max

PLANTILLA_TOKENS = "djangom/acciones/tokens.html"


def _texto(error: acciones.ErrorDeAccion) -> str:
    detalle = "; ".join(f"{e['campo']}: {e['mensaje']}" if e["campo"] else e["mensaje"] for e in error.errores)
    return f"{error.mensaje} {detalle}".strip() if detalle and detalle not in error.mensaje else error.mensaje


def _fecha(iso: str | None) -> str:
    """La salida de la acción trae ISO en UTC; la pantalla, la hora local sin segundos."""
    if not iso:
        return ""
    return timezone.localtime(datetime.fromisoformat(iso)).strftime("%Y-%m-%d %H:%M")


def _pagina_tokens(request, *, nuevo=None, valor="", form=None, error="", status=200):
    listado = acciones.ejecutar("acciones.tokens", request.user, {"inactivos": True}).salida
    for t in listado["tokens"]:
        t["caduca_texto"], t["ultimo_uso_texto"] = _fecha(t["caduca_en"]), _fecha(t["ultimo_uso"])
    cuentas = []
    if permisos.es_admin(request.user):
        cuentas = get_user_model().objects.filter(cuenta_de_servicio__isnull=False, is_active=True)
    contexto = {
        "tokens": listado["tokens"],
        "ocultos": listado["ocultos"],
        "nuevo": nuevo,
        "valor": valor,
        "form": form or {"nombre": "", "via": "rest", "caduca_dias": 90, "alcance": "", "usuario_id": ""},
        "error": error,
        "vias": ViaDeToken.choices,
        "dias_max": dias_max(),
        "cuentas": cuentas.order_by("username") if cuentas else [],
        "puede_editar": permisos.puede(request.user, "agentes.editar"),
    }
    respuesta = render(request, PLANTILLA_TOKENS, contexto, status=status)
    add_never_cache_headers(respuesta)
    return respuesta


@requiere("agentes.ver")
def tokens(request):
    return _pagina_tokens(request)


@require_POST
@requiere("agentes.editar")
def crear_token(request):
    form = {
        campo: request.POST.get(campo, "").strip()
        for campo in ("nombre", "via", "caduca_dias", "alcance", "usuario_id")
    }
    datos = {"nombre": form["nombre"], "via": form["via"] or "rest", "caduca_dias": id_entero(form["caduca_dias"]) or 0}
    if form["usuario_id"]:
        datos["usuario_id"] = id_entero(form["usuario_id"])
    if form["alcance"]:
        try:
            datos["alcance"] = json.loads(form["alcance"])
        except ValueError:
            return _pagina_tokens(request, form=form, error="El alcance no es JSON válido.", status=422)
    try:
        token = acciones.ejecutar("acciones.crear_token", request.user, datos).valor
    except acciones.ErrorDeAccion as error:
        return _pagina_tokens(request, form=form, error=_texto(error), status=422)
    return _pagina_tokens(request, nuevo=token, valor=token.valor_en_claro)


@require_POST
@requiere("agentes.editar")
def revocar_token(request, pk):
    try:
        acciones.ejecutar("acciones.revocar_token", request.user, {"id": pk})
    except acciones.ErrorDeAccion as error:
        messages.error(request, _texto(error))
    else:
        messages.success(request, "Token revocado: deja de servir de inmediato.")
    return redirect(reverse("djangom_acciones_crm:tokens"))


@requiere("agentes.ver")
def confirmaciones(request):
    listado = acciones.ejecutar("acciones.confirmaciones", request.user).salida
    for c in listado["confirmaciones"]:
        c["caduca_texto"] = _fecha(c["caduca_en"])
        c["datos_json"] = json.dumps(c["datos"], ensure_ascii=False, indent=2)
        c["resumen_json"] = json.dumps(c["resumen"], ensure_ascii=False, indent=2) if c["simulada"] else ""
    contexto = {**listado, "puede_editar": permisos.puede(request.user, "agentes.editar")}
    return render(request, "djangom/acciones/confirmaciones.html", contexto)


@require_POST
@requiere("agentes.editar")
def decidir(request, pk):
    aprobar = request.POST.get("decision") == "aprobar"
    nombre = "acciones.aprobar_confirmacion" if aprobar else "acciones.rechazar_confirmacion"
    motivo = request.POST.get("motivo", "").strip()
    if not aprobar and not motivo:
        messages.error(request, "Rechazar lleva motivo: escribe por qué.")
        return redirect(reverse("djangom_acciones_crm:confirmaciones"))
    try:
        acciones.ejecutar(nombre, request.user, {"id": pk, "motivo": motivo})
    except acciones.ErrorDeAccion as error:
        messages.error(request, _texto(error))
    else:
        texto = "Aprobada: el agente puede repetir la llamada una vez." if aprobar else "Rechazada."
        messages.success(request, texto)
    return redirect(reverse("djangom_acciones_crm:confirmaciones"))
