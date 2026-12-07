"""Las dos envolturas de toda vista del portal: `publica` (sin sesión: entrar, recuperar) y `de_portal` (con sesión).

Encabezados propios en cada respuesta, también en el 404: el portal es público aunque el proyecto traiga su CSP en modo
reporte. La política se escribe aquí y ContentSecurityPolicyMiddleware no pisa un encabezado que ya viene; tiene la
misma forma que la de `djangom.despliegue.ajustes._csp`, así una plantilla de proyecto con nonce funciona igual.
"""

from functools import wraps

from django.contrib.auth.decorators import login_not_required
from django.http import Http404
from django.middleware.csp import get_nonce
from django.shortcuts import redirect, render
from django.utils.cache import patch_vary_headers
from django.utils.csp import CSP, build_policy
from django.views.decorators.csrf import csrf_protect

from djangom import contexto
from djangom.conf import ajuste

from . import sesion

CSP_PORTAL = {
    "default-src": [CSP.SELF],
    "script-src": [CSP.SELF, CSP.NONCE],
    "style-src": [CSP.SELF],
    "img-src": [CSP.SELF, "data:"],
    "font-src": [CSP.SELF],
    "connect-src": [CSP.SELF],
    "object-src": [CSP.NONE],
    "base-uri": [CSP.SELF],
    "form-action": [CSP.SELF],
    "frame-ancestors": [CSP.NONE],
}


def plantilla_base() -> str:
    """Nunca PLANTILLA_BASE: esa es el marco del CRM, con el menú del personal."""
    return ajuste("PORTAL_PLANTILLA_BASE", "djangom/portal/base.html")


def encabezados(request, respuesta):
    respuesta["Cache-Control"] = "private, no-store"
    respuesta["X-Content-Type-Options"] = "nosniff"
    respuesta["X-Frame-Options"] = "DENY"
    # El enlace del correo lleva el token en la ruta: no debe salir en un Referer.
    respuesta["Referrer-Policy"] = "no-referrer"
    respuesta["Cross-Origin-Opener-Policy"] = "same-origin"
    # str(): un servidor WSGI real rechaza una llave que sea el enum; el cliente de pruebas no.
    respuesta[str(CSP.HEADER_ENFORCE)] = build_policy(ajuste("PORTAL_CSP", CSP_PORTAL), get_nonce(request))
    patch_vary_headers(respuesta, ["Cookie"])
    return respuesta


def _no_encontrado(request):
    """Mismo cuerpo para lo ajeno y lo inexistente: el 404 del proyecto podría repetir el mensaje de quien lo lanzó."""
    return render(request, "djangom/portal/no_encontrado.html", {"plantilla_base": plantilla_base()}, status=404)


def publica(vista):
    """Corre la vista con contexto contaminado (y dentro de `usar`: si no, la marca se quedaría en el hilo para la
    siguiente petición). CSRF con el decorador: no depende de que el proyecto traiga el middleware."""

    @wraps(vista)
    def envoltura(request, *args, **kwargs):
        with contexto.usar():
            contexto.contaminar()
            try:
                respuesta = vista(request, *args, **kwargs)
            except Http404:
                respuesta = _no_encontrado(request)
        return encabezados(request, respuesta)

    return login_not_required(csrf_protect(envoltura))


def de_portal(vista):
    """Sin sesión válida, a la entrada del portal. Una sesión del CRM no cuenta: aquí no se mira `request.user`."""

    @wraps(vista)
    def con_cuenta(request, *args, **kwargs):
        cuenta = sesion.cuenta_de(request)
        if cuenta is None:
            respuesta = redirect("djangom_portal:entrar")
            sesion.olvidar(respuesta)
            return respuesta
        request.cuenta_portal = cuenta
        return vista(request, *args, **kwargs)

    return publica(con_cuenta)
