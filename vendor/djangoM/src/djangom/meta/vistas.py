"""La pantalla de referencia del alta con un botón: el botón y el estado de cada paso. Cada CRM hace la suya con las acciones
de `acciones.py`. Toda escritura va por `acciones.ejecutar`, salvo emitir el estado, que no debe quedar en la bitácora.

Lo que el SDK de Facebook pide de la CSP y de la cabecera COOP se abre solo en `pantalla`, y solo lo necesario:

- `script-src`: `alta.js` entra por 'self' y él carga el SDK. El host de Facebook hace falta aunque la política lleve nonce,
  porque `sdk.js` es un cargador de 12 KB que inserta su propio `<script>` sin nonce (revisado el 2026-11-04). Sin guion en
  línea, ni `onclick` ni `unsafe-inline`, a diferencia del ejemplo de Meta. El SDK no usa `eval`.
- `frame-src`, `connect-src`, `img-src`: el SDK abre iframes y bitácoras en `*.facebook.com` y sus estáticos están en
  `connect.facebook.net` y `static.xx.fbcdn.net`.
- `style-src` sigue sin abrirse: el SDK inyecta un `<style>` para sus diálogos en la página, y el flujo corre en una ventana
  aparte que trae su propia política. Lo bloqueado solo deja un aviso en la consola.
- `Cross-Origin-Opener-Policy`: `djangom.despliegue.seguridad` manda `same-origin`, que corta el vínculo con la ventana de Meta
  y con eso el código y los ids nunca llegarían. Esta página manda `same-origin-allow-popups`, lo mismo que sirve el SDK, y
  SecurityMiddleware no pisa una cabecera ya puesta.

Con el ajuste apagado todo responde 404, antes de mirar la sesión o el permiso."""

import secrets
from functools import wraps

from django.conf import settings
from django.contrib import messages
from django.db import transaction
from django.http import Http404
from django.shortcuts import redirect, render
from django.utils.csp import CSP
from django.views.decorators.cache import never_cache
from django.views.decorators.csp import csp_override, csp_report_only_override
from django.views.decorators.http import require_POST, require_safe

from djangom import acciones, permisos
from djangom.conf import ajuste

from . import alta, graph
from .acciones import ADMINISTRAR, resumen_alta
from .models import AltaWhatsapp

SDK_URL = "https://connect.facebook.net/en_US/sdk.js"
LLAVE_SESION = "djangom_meta_alta"
POR_PAGINA = 30
FACEBOOK = "https://*.facebook.com"
CSP_DEL_SDK = {
    "script-src": ["https://connect.facebook.net"],
    "connect-src": [FACEBOOK],
    "frame-src": [FACEBOOK],
    "img-src": [FACEBOOK, "https://connect.facebook.net", "https://static.xx.fbcdn.net"],
}


def _solo_activa(vista):
    @wraps(vista)
    def envoltura(request, *args, **kwargs):
        if not alta.activa():
            raise Http404("El alta con un botón está apagada.")
        return vista(request, *args, **kwargs)

    return envoltura


def _ampliar_csp(politica) -> dict:
    """La política del proyecto más lo del SDK. Una directiva ausente hereda `default-src`: se parte de ella para no cerrar
    lo que `default-src` ya dejaba."""
    ampliada = dict(politica)
    for directiva, origenes in CSP_DEL_SDK.items():
        actuales = ampliada.get(directiva, ampliada.get("default-src", []))
        actuales = [actuales] if isinstance(actuales, str) else list(actuales)
        actuales = [o for o in actuales if o != CSP.NONE]
        ampliada[directiva] = [*actuales, *(o for o in origenes if o not in actuales)]
    return ampliada


def _llave_de_sesion(request) -> str:
    """Un valor propio y no `session_key`: esa cambia a cada escritura con el backend de cookies firmadas."""
    if LLAVE_SESION not in request.session:
        request.session[LLAVE_SESION] = secrets.token_urlsafe(32)
    return request.session[LLAVE_SESION]


def _pagina(request):
    faltan = alta.problemas()
    contexto = {
        "plantilla_base": ajuste("PLANTILLA_BASE", "djangom/base.html"),
        "faltan": faltan,
        "altas": [resumen_alta(a) for a in permisos.visibles(request.user, AltaWhatsapp)[:POR_PAGINA]],
    }
    if not faltan:
        contexto |= {
            "app_id": ajuste("META_APP_ID", ""), "config_id": ajuste("META_EMBEDDED_SIGNUP_CONFIG_ID", ""),
            "version": graph.version(), "sdk": ajuste("META_EMBEDDED_SIGNUP_SDK", SDK_URL),
            "estado": alta.emitir_estado(request.user, _llave_de_sesion(request)),
        }  # fmt: skip
    return render(request, "djangom/meta/alta.html", contexto)


@_solo_activa
@never_cache
@require_safe
@permisos.requiere(ADMINISTRAR)
def pantalla(request):
    vista = _pagina
    if settings.SECURE_CSP:
        vista = csp_override(_ampliar_csp(settings.SECURE_CSP))(vista)
    if settings.SECURE_CSP_REPORT_ONLY:
        vista = csp_report_only_override(_ampliar_csp(settings.SECURE_CSP_REPORT_ONLY))(vista)
    respuesta = vista(request)
    respuesta["Cross-Origin-Opener-Policy"] = "same-origin-allow-popups"
    return respuesta


def _ejecutar(request, nombre: str, datos: dict) -> None:
    try:
        acciones.ejecutar(nombre, request.user, datos)
    except acciones.NoEncontrado:
        raise Http404("No se encontró.") from None
    except acciones.ErrorDeAccion as error:
        detalle = "; ".join(e["mensaje"] for e in error.errores if e.get("mensaje"))
        messages.error(request, detalle or error.mensaje)


# Sin transacción de petición: con ATOMIC_REQUESTS los pasos correrían dentro de ella, no al confirmar cada uno.
@transaction.non_atomic_requests
@_solo_activa
@require_POST
@permisos.requiere(ADMINISTRAR)
def recibir(request):
    post = request.POST
    _ejecutar(request, "meta.recibir_alta", {
        "estado": post.get("estado", ""), "sesion": request.session.get(LLAVE_SESION, ""), "code": post.get("code", ""),
        "waba_id": post.get("waba_id", ""), "phone_number_id": post.get("phone_number_id", ""),
        "business_id": post.get("business_id", ""), "evento": post.get("evento", ""), "pin": post.get("pin", ""),
    })  # fmt: skip
    return redirect("djangom_meta:alta")


@transaction.non_atomic_requests
@_solo_activa
@require_POST
@permisos.requiere(ADMINISTRAR)
def reanudar(request, pk):
    _ejecutar(request, "meta.reanudar_alta", {"id": pk, "pin": request.POST.get("pin", "")})
    return redirect("djangom_meta:alta")


@_solo_activa
@require_POST
@permisos.requiere(ADMINISTRAR)
def descartar(request, pk):
    _ejecutar(request, "meta.descartar_alta", {"id": pk})
    return redirect("djangom_meta:alta")
