"""Pone la organización activa de la sesión en djangom.contexto mientras dura la petición."""

from djangom import contexto

from .activa import de_sesion


class OrganizacionMiddleware:
    """Va después de AuthenticationMiddleware. Sin sesión iniciada no consulta nada."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        usuario = getattr(request, "user", None)
        if usuario is None or not usuario.is_authenticated:
            return self.get_response(request)
        pk = de_sesion(usuario, getattr(request, "session", None))
        if pk is None:
            return self.get_response(request)
        with contexto.usar(organizacion=pk):
            return self.get_response(request)
