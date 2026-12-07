"""Autorización OAuth con consentimiento propio: quién pide, a dónde regresa, y qué módulos podrá ver y mover.

Sobre el AuthorizationView de DOT (login, PKCE, CIMD, `iss`). Lo que agrega: exige el permiso de conectar agentes,
exige que `resource` sea la URL de este MCP (RFC 8707), y al aprobar crea la Concesion con el alcance marcado y la
pasa al validador para ligarla al código. Sin concesión no sale código: con `skip_authorization` o
`approval_prompt=auto` y un token previo, el GET muestra la pantalla igual, en vez de emitir el código.

Un cliente que llegó solo (DCR o CIMD) puso su propio nombre: la pantalla lo rotula «sin verificar» junto al host de su
redirect_uri, que es lo que la persona debe reconocer.
"""

from urllib.parse import urlsplit

from django.shortcuts import render
from oauth2_provider.exceptions import OAuthToolkitError
from oauth2_provider.models import get_application_model
from oauth2_provider.views import AuthorizationView
from oauthlib.oauth2 import AccessDeniedError

from djangom import permisos

from . import concesiones

PLANTILLA = "djangom/mcp/consentimiento.html"
AUTOREGISTRADOS = ("dcr", "cimd")  # Application.registration_source de DOT: el nombre lo eligió el cliente


class _MostrarPantalla(Exception):
    """DOT quiso aprobar sin pantalla (skip_authorization, approval_prompt=auto): se muestra el consentimiento."""


def _error(request, titulo: str, texto: str, status: int):
    contexto = {"error": {"error": titulo, "description": texto}}
    return render(request, PLANTILLA, contexto, status=status)


class Autorizar(AuthorizationView):
    template_name = PLANTILLA

    def dispatch(self, request, *args, **kwargs):
        self._concesion = None
        if request.user.is_authenticated and not permisos.puede(request.user, concesiones.PERMISO_CONECTAR):
            return _error(request, "Sin permiso", "Tu rol no permite conectar agentes de IA a este CRM.", 403)
        return super().dispatch(request, *args, **kwargs)

    def _recurso_valido(self, valores: list[str]) -> bool:
        return [concesiones.normal(v) for v in valores] == [concesiones.recurso(self.request)]

    def get(self, request, *args, **kwargs):
        if request.user.is_authenticated and not self._recurso_valido(request.GET.getlist("resource")):
            return _error(
                request,
                "Recurso inválido",
                f"La conexión debe pedir el recurso {concesiones.recurso(request)} (parámetro resource).",
                400,
            )
        try:
            return super().get(request, *args, **kwargs)
        except _MostrarPantalla:
            return self.render_to_response(self.get_context_data(**self.oauth2_data))

    def get_context_data(self, **kwargs):
        contexto = super().get_context_data(**kwargs)
        aplicacion = kwargs.get("application")
        if aplicacion is not None:
            contexto["cliente"] = concesiones.host_cliente(aplicacion, kwargs.get("redirect_uri", ""))
            contexto["regreso"] = urlsplit(kwargs.get("redirect_uri", "")).netloc
            contexto["modulos"] = concesiones.opciones(self.request.user)
            contexto["recurso"] = concesiones.recurso(self.request)
            contexto["sin_verificar"] = getattr(aplicacion, "registration_source", "") in AUTOREGISTRADOS
        return contexto

    def form_valid(self, form):
        datos = form.cleaned_data
        if datos.get("allow"):
            if not self._recurso_valido((datos.get("resource") or "").split()):
                return _error(self.request, "Recurso inválido", "El recurso de la conexión no es este CRM.", 400)
            aplicacion = get_application_model().objects.get(client_id=datos["client_id"])
            alcance = concesiones.alcance_de(
                self.request.user, self.request.POST.getlist("ver"), self.request.POST.getlist("mover")
            )
            if not alcance["ver"] and not alcance["mover"]:
                return _error(
                    self.request, "Nada que conceder", "Marca al menos un módulo que el agente pueda ver.", 400
                )
            self._concesion = concesiones.crear(
                self.request.user,
                aplicacion,
                alcance,
                concesiones.recurso(self.request),
                concesiones.host_cliente(aplicacion, datos.get("redirect_uri", "")),
            )
        return super().form_valid(form)

    def create_authorization_response(self, request, scopes, credentials, allow):
        if allow and self._concesion is None and request.method == "GET":
            raise _MostrarPantalla
        if allow and self._concesion is None:
            raise OAuthToolkitError(error=AccessDeniedError(state=credentials.get("state")))
        if allow:
            credentials["djangom_concesion"] = self._concesion.pk
        try:
            return super().create_authorization_response(request, scopes, credentials, allow)
        except OAuthToolkitError:
            if self._concesion is not None:
                self._concesion.delete()
            raise
