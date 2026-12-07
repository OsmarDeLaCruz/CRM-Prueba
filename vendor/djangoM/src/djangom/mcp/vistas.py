"""El endpoint MCP (POST único, JSON sin SSE) y el documento de recurso protegido (RFC 9728).

Orden de revisión: método HTTP (GET/DELETE 405), Origin (403), tamaño (413), token (401 con `WWW-Authenticate:
Bearer resource_metadata=...`), tipo de contenido (415), JSON (400), y el mensaje a `protocolo`. Cada llamada corre
dentro de `contexto.usar(via="mcp", token_id="oauth:<concesión>", alcance=<el de la concesión>)`.
"""

import json
from urllib.parse import urlsplit

from django.contrib.auth.decorators import login_not_required
from django.core.exceptions import RequestDataTooBig
from django.http import HttpResponse, JsonResponse
from django.urls import NoReverseMatch, reverse
from django.utils.decorators import method_decorator
from django.views.decorators.csrf import csrf_exempt
from oauth2_provider.views import OAuthProtectedResourceMetadataView

from djangom import contexto
from djangom.conf import ajuste
from djangom.web.cuerpo import leer_cuerpo

from . import concesiones, protocolo
from .ajustes import SCOPE


def _origen(url: str) -> str:
    partes = urlsplit(url)
    return f"{partes.scheme}://{partes.netloc}".lower()


def _origen_valido(request) -> bool:
    origen = request.headers.get("Origin")
    if not origen:
        return True  # los clientes de servidor (Claude, ChatGPT) no mandan Origin; un navegador sí
    permitidos = {_origen(concesiones.recurso(request))} | {_origen(o) for o in ajuste("MCP_ORIGENES", [])}
    return origen.rstrip("/").lower() in permitidos


def _no_autorizado(request, motivo: str = "") -> HttpResponse:
    valor = f'Bearer resource_metadata="{concesiones.url_prm(request)}", scope="{SCOPE}"'
    if motivo:
        valor += f', error="invalid_token", error_description="{motivo}"'
    respuesta = JsonResponse({"error": "invalid_token" if motivo else "unauthorized"}, status=401)
    respuesta["WWW-Authenticate"] = valor
    return respuesta


def url_confirmaciones(request) -> str:
    try:
        ruta = reverse("djangom_acciones_crm:confirmaciones")
    except NoReverseMatch:
        return ajuste("MCP_URL_CONFIRMACIONES", "")
    return concesiones.emisor(request) + ruta


def _json_rpc(estado: int, cuerpo: dict | None) -> HttpResponse:
    if cuerpo is None:
        return HttpResponse(status=estado)
    return JsonResponse(cuerpo, status=estado, json_dumps_params={"ensure_ascii": False})


@csrf_exempt
@login_not_required
def mcp(request):
    if request.method != "POST":
        respuesta = HttpResponse(status=405)
        respuesta["Allow"] = "POST"
        return respuesta
    if not _origen_valido(request):
        _, cuerpo = protocolo.error(None, protocolo.INVALID_REQUEST, "Origin no permitido.")
        return _json_rpc(403, cuerpo)
    maximo = int(ajuste("MCP_CUERPO_MAX", 1_000_000))
    try:
        largo = int(request.META.get("CONTENT_LENGTH") or 0)
    except ValueError:
        largo = 0
    if largo > maximo:
        return HttpResponse(status=413)
    tipo, _, valor = request.headers.get("Authorization", "").partition(" ")
    if tipo.lower() != "bearer" or not valor.strip():
        return _no_autorizado(request)
    concesion = concesiones.de_token(valor.strip(), concesiones.recurso(request))
    if concesion is None:
        return _no_autorizado(request, "El token no es válido para este recurso.")
    if request.content_type != "application/json":
        return HttpResponse(status=415)
    try:
        crudo = leer_cuerpo(request, maximo)
    except RequestDataTooBig:
        return HttpResponse(status=413)
    try:
        mensaje = json.loads(crudo)
    except (ValueError, UnicodeDecodeError):
        return _json_rpc(*protocolo.error(None, protocolo.PARSE, "El cuerpo no es JSON."))
    cabeceras = {k.lower(): v for k, v in request.headers.items()}
    with contexto.usar(via="mcp", token_id=f"oauth:{concesion.pk}", alcance=concesion.alcance):
        estado, cuerpo = protocolo.atender(mensaje, cabeceras, concesion.usuario, url_confirmaciones(request))
    return _json_rpc(estado, cuerpo)


@method_decorator(login_not_required, name="dispatch")
class RecursoProtegido(OAuthProtectedResourceMetadataView):
    """RFC 9728 en la raíz y en la sub-ruta del MCP: el `resource` es siempre la URL del MCP (MCP_RECURSO o la de
    Django), y el servidor de autorización es este mismo origen."""

    def get_resource(self, request):
        return concesiones.recurso(request)

    def get_authorization_servers(self, request):
        return [concesiones.emisor(request)]

    def get_scopes_supported(self):
        return [SCOPE]

    def get_resource_name(self):
        return ajuste("MCP_NOMBRE", "") or super().get_resource_name()
