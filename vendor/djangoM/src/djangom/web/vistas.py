"""Utilidades comunes de vistas, y las vistas del marco: entrar, salir, CSRF vencido, la puerta del admin y la salud.

Una sola forma de responder a una acción POST (`responder`), sea cual sea quien la mandó:

- fetch que pide JSON (cimejal, `form[data-ajax]` de app.js): `{"ok", "mensaje"|"error", "errores"}` con 200 o 400;
- htmx (Creativo): éxito → 204 con HX-Redirect y el aviso en messages; error → el fragmento del diálogo con su form
  (si se da `plantilla`) o el mismo JSON 400 que lee el manejador de `htmx:responseError`;
- formulario normal: éxito → aviso + redirect a `next`; error → la página con su form y 422 (con `plantilla`) o
  aviso + redirect.

Las cabeceras propias se llaman `X-CRM-*` como en los dos CRM de origen, para que su app.js funcione sin cambios.
"""

import re
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import views as auth_views
from django.contrib.auth.decorators import login_not_required
from django.contrib.auth.views import redirect_to_login
from django.core.paginator import Paginator
from django.db import DatabaseError, connection
from django.forms.forms import NON_FIELD_ERRORS
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.shortcuts import redirect, render, resolve_url
from django.urls import NoReverseMatch, reverse
from django.utils.decorators import method_decorator
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_safe

# Encabezado que manda el JS de djangom.ui al enviar un form[data-ajax]: tras el éxito la página se recarga,
# así que el aviso viaja como mensaje de Django para pintarse en la página siguiente.
ENCABEZADO_RECARGA = "X-CRM-Recargar"
# Respuesta a un token CSRF vencido: el JS de djangom.ui la distingue de un 403 de permisos.
CABECERA_ERROR = "X-CRM-Error"
# Respuesta a una petición sin sesión: el JS de djangom.ui conserva el borrador del diálogo para cuando vuelva a entrar.
CABECERA_SESION = "X-CRM-Sesion"
# pk de quien atendió una petición de htmx o fetch (djangom.web.middleware.QuienRespondeMiddleware).
CABECERA_USUARIO = "X-CRM-Usuario"

AVISO_CSRF = (
    "La página se quedó vieja o tu sesión cambió (entraste o saliste en otra pestaña). Recárgala e inténtalo de nuevo."
)


# --- Quién pregunta y a dónde volver ---------------------------------------------------------------


def es_htmx(request: HttpRequest) -> bool:
    return request.headers.get("HX-Request") == "true"


def quiere_json(request: HttpRequest) -> bool:
    """fetch que espera JSON (el JS de djangom.ui manda X-Requested-With o Accept: application/json). htmx no cuenta aquí."""
    return request.headers.get("X-Requested-With") == "XMLHttpRequest" or "application/json" in request.headers.get(
        "Accept", ""
    )


def es_segura(request: HttpRequest, url: str) -> bool:
    """URL del mismo sitio. Rechaza «//otro.sitio/x», «/\\otro.sitio/x» y esquemas como javascript:."""
    return bool(url) and url_has_allowed_host_and_scheme(
        url, allowed_hosts={request.get_host()}, require_https=request.is_secure()
    )


def destino_seguro(request: HttpRequest, defecto: str, ancla: str | None = None) -> str:
    """`next` (POST o GET) si es una URL local segura; si no, `defecto`.

    Con `ancla`, el destino conserva su ruta y su query string pero va a `#<ancla>`: la acción decide
    a dónde volver en la página después de ver el resultado (p. ej. el checklist que quedó completo).
    """
    destino = request.POST.get("next") or request.GET.get("next")
    if not es_segura(request, destino or ""):
        destino = defecto
    if ancla:
        destino = f"{destino.split('#', 1)[0]}#{ancla}"
    return destino


def volver(request: HttpRequest, defecto: str, ancla: str | None = None):
    """Redirect a `destino_seguro(request, defecto, ancla)`."""
    return redirect(destino_seguro(request, defecto, ancla))


def redirigir_htmx(url: str) -> HttpResponse:
    """Tras guardar desde un diálogo: el navegador va a `url` (con los avisos de messages)."""
    respuesta = HttpResponse(status=204)
    respuesta["HX-Redirect"] = url
    return respuesta


def pagina_de_origen(request: HttpRequest) -> str:
    """Ruta local de la página que tenía abierta quien hizo la petición, para volver a ella (después de entrar, de
    cambiar la contraseña o de recargar una página vencida). Cadena vacía si no hay una confiable.

    htmx manda HX-Current-URL; fetch y los formularios, Referer. Un POST apunta a una acción (/registros/5/etapa/) que
    no se puede abrir con GET: volver ahí daría un 405. Sin cabecera confiable se usa la ruta pedida si es GET.
    La ruta también se valida: «//otro.sitio/x» o «/\\otro.sitio/x» en un enlace llevan a otro dominio (cimejal R20).
    """
    ruta = ""
    for cabecera in ("HX-Current-URL", "Referer"):
        url = request.headers.get(cabecera, "")
        if es_segura(request, url):
            partes = urlsplit(url)
            ruta = partes.path + (f"?{partes.query}" if partes.query else "")
            break
    else:
        ruta = request.get_full_path() if request.method in ("GET", "HEAD") else ""
    return ruta if url_has_allowed_host_and_scheme(ruta, allowed_hosts={request.get_host()}) else ""


# --- Datos que llegan en la URL ---------------------------------------------------------------------

# Hasta 18 dígitos: cabe en el BigAutoField de Postgres (9.2e18) sin que la consulta truene por desbordamiento.
_ID = re.compile(r"[0-9]{1,18}")


def id_entero(valor) -> int | None:
    """El id que llega en la URL o en un formulario (?registro=, pedido=), o None si no es un número de registro.

    No vale str.isdigit(): acepta «²», «①» o «١٢», que int() rechaza o que la base no entiende, y la vista daba 500
    (Creativo H135). Solo dígitos ASCII, sin signo ni decimales; los espacios de los lados se ignoran.
    """
    if not isinstance(valor, str):
        return None
    valor = valor.strip()
    return int(valor) if _ID.fullmatch(valor) else None


def paginar(request: HttpRequest, queryset, por_pagina: int = 50):
    """La página `?pagina=` del queryset; un número fuera de rango o que no es número da la última o la primera."""
    paginador = Paginator(queryset, por_pagina)
    return paginador.get_page(request.GET.get("pagina"))


# --- Errores de formularios ------------------------------------------------------------------------


class MensajeDeError(str):
    """Texto del primer error (se usa como str) que además carga los errores por campo del form.

    Así `responder(request, url, errores_de(form), ok=False)` devuelve, en JSON, `errores` por campo
    sin que cada vista tenga que pasar el form.
    """

    errores: dict[str, list[str]]


def errores_por_campo(form) -> dict[str, list[str]]:
    """{nombre del control en el HTML: [mensajes]}. Los errores que no son de un campo van en "__all__"."""
    return {
        (campo if campo == NON_FIELD_ERRORS else form.add_prefix(campo)): [str(e) for e in lista]
        for campo, lista in form.errors.items()
        if lista
    }


def errores_de(form) -> MensajeDeError:
    """Primer error legible de un form, para avisos y respuestas JSON (con los errores por campo)."""
    texto = "Revisa los datos."
    for campo, errores in form.errors.items():
        if errores:
            etiqueta = form.fields[campo].label if campo in form.fields else ""
            texto = f"{etiqueta}: {errores[0]}" if etiqueta and campo != NON_FIELD_ERRORS else str(errores[0])
            break
    mensaje = MensajeDeError(texto)
    mensaje.errores = errores_por_campo(form)
    return mensaje


def _carga_json(mensaje, ok: bool, datos: dict | None, form) -> dict:
    payload = {"ok": ok, "mensaje" if ok else "error": str(mensaje), **(datos or {})}
    errores = errores_por_campo(form) if form is not None else getattr(mensaje, "errores", None)
    if not ok and errores:
        payload["errores"] = errores
    return payload


def responder(
    request: HttpRequest,
    defecto: str,
    mensaje: str,
    ok: bool = True,
    datos: dict | None = None,
    form=None,
    ancla: str | None = None,
    plantilla: str | None = None,
    contexto: dict | None = None,
):
    """Respuesta uniforme para acciones POST, sea fetch (JSON), htmx o un formulario normal (ver el docstring del
    módulo). `defecto` es a dónde volver si no llega un `next` seguro; `ancla` cambia el fragmento del destino.

    Un error de validación lleva `errores` por campo ({nombre: [mensajes]}), tomados de `form` o del mensaje que
    produjo `errores_de(form)`; formularios.js los pinta bajo cada campo del diálogo (cimejal D2). Con `plantilla`, htmx y el
    formulario normal reciben la plantilla con `form` (y `contexto`) para que lo escrito no se pierda.
    """
    if es_htmx(request):
        if ok:
            messages.success(request, mensaje, fail_silently=True)
            return redirigir_htmx(destino_seguro(request, defecto, ancla))
        if plantilla:
            # 200 y no 422: htmx no pinta una respuesta 4xx sin configurarlo, y el diálogo debe volver con sus errores.
            return render(request, plantilla, {"form": form, "mensaje": mensaje, **(contexto or {})})
        return JsonResponse(_carga_json(mensaje, ok, datos, form), status=400)
    if quiere_json(request):
        if ok and request.headers.get(ENCABEZADO_RECARGA):
            messages.success(request, mensaje, fail_silently=True)
        return JsonResponse(_carga_json(mensaje, ok, datos, form), status=200 if ok else 400)
    if not ok and plantilla:
        return render(request, plantilla, {"form": form, "mensaje": mensaje, **(contexto or {})}, status=422)
    (messages.success if ok else messages.error)(request, mensaje, fail_silently=True)
    return volver(request, defecto, ancla)


# --- CSRF vencido ----------------------------------------------------------------------------------


@login_not_required
def csrf_fallo(request: HttpRequest, reason: str = ""):
    """CSRF_FAILURE_VIEW. Casi siempre es una pestaña vieja: se entró o se salió en otra y el token rotó.

    A htmx y a fetch les responde JSON con el texto, `recargar` y la cabecera X-CRM-Error: csrf, que el JS de djangom.ui distingue
    de un 403 de permisos. A un formulario normal, la página 403_csrf.html con `volver`: la página del formulario, por
    GET (trae un token nuevo; «Atrás» podría restaurar el viejo). `volver` se valida (cimejal R20).
    """
    if es_htmx(request) or quiere_json(request):
        respuesta = JsonResponse({"ok": False, "error": AVISO_CSRF, "recargar": True}, status=403)
    else:
        respuesta = render(
            request, "403_csrf.html", {"volver": pagina_de_origen(request), "reason": reason}, status=403
        )
    respuesta[CABECERA_ERROR] = "csrf"
    return respuesta


# --- Sesión ----------------------------------------------------------------------------------------


class Entrar(auth_views.LoginView):
    """Login con el límite de intentos a la vista: si django-axes está configurado (AXES_FAILURE_LIMIT y
    AXES_COOLOFF_TIME), la pantalla avisa cuántos intentos quedan antes de la pausa. Sin axes no dice nada."""

    redirect_authenticated_user = True

    def get_context_data(self, **kwargs):
        contexto = super().get_context_data(**kwargs)
        limite = getattr(settings, "AXES_FAILURE_LIMIT", None)
        pausa = getattr(settings, "AXES_COOLOFF_TIME", None)
        if limite and hasattr(pausa, "total_seconds"):
            contexto["intentos"] = limite
            contexto["pausa_min"] = int(pausa.total_seconds() // 60)
        return contexto


@method_decorator(login_not_required, name="dispatch")
class Salir(auth_views.LogoutView):
    """Cerrar sesión sigue siendo solo por POST (un GET que cierra sesión se dispara desde cualquier página ajena).

    Un GET a /salir/ (escrito a mano o desde un marcador) no da un 405 en blanco: pregunta si se quiere salir.
    Sin sesión no hay nada que cerrar: va al login sin next, porque con next=/salir/ quien acababa de entrar caía en
    «¿Cierras tu sesión?» (Creativo H07). Un POST sin sesión también pasa (sale como siempre) en vez de pedir login.
    """

    http_method_names = ["get", "post", "options"]

    def get_default_redirect_url(self):
        # Sin LOGOUT_REDIRECT_URL, al login (no hay plantilla logged_out.html: salir siempre lleva a entrar).
        if self.next_page or settings.LOGOUT_REDIRECT_URL:
            return super().get_default_redirect_url()
        return resolve_url(settings.LOGIN_URL)

    def get(self, request, *args, **kwargs):
        if not request.user.is_authenticated:
            return redirect(settings.LOGIN_URL)
        return render(request, "registration/salir.html")


@login_not_required
def admin_entrar(request: HttpRequest):
    """Reemplaza el login del admin: un solo login para todo el sistema. Va en urls antes de admin.site.urls:

        path("admin/login/", admin_entrar),

    Quien ya entró pero no es staff vuelve al inicio (LOGIN_REDIRECT_URL) con un aviso, en vez del segundo formulario
    de login del admin que lo invitaba a «autenticarse con otra cuenta».
    """
    try:
        indice = reverse("admin:index")
    except NoReverseMatch:
        indice = "/"
    siguiente = request.GET.get("next") or indice
    if not es_segura(request, siguiente):
        siguiente = indice
    if not request.user.is_authenticated:
        return redirect_to_login(siguiente)
    if request.user.is_active and request.user.is_staff:
        return redirect(siguiente)
    messages.info(request, "Esa sección solo la abre el administrador.", fail_silently=True)
    return redirect(resolve_url(settings.LOGIN_REDIRECT_URL))


# --- Salud -----------------------------------------------------------------------------------------


@login_not_required
@require_safe
@never_cache
def salud(request: HttpRequest):
    """Chequeo de salud para el HEALTHCHECK del contenedor (Dockerfile) y el proxy (Coolify).

    Responde 200 «ok» en texto plano, sin sesión, sin plantilla y sin consultar la base: dice que gunicorn y Django
    contestan, no que la base esté arriba (una caída de la base no debe sacar al contenedor del balanceo; las páginas
    muestran su propio error). Debe ser la única ruta exenta de la redirección a HTTPS (SECURE_REDIRECT_EXEMPT =
    [r"^salud/$"]), porque el chequeo entra por HTTP dentro del contenedor; el login nunca (cimejal R19).
    """
    return HttpResponse("ok", content_type="text/plain; charset=utf-8")


@login_not_required
@require_safe
@never_cache
def salud_base(request: HttpRequest):
    """Como `salud`, pero también hace una ida y vuelta a la base: 200 «ok» o 503 «sin base».

    Para el monitoreo externo (uptime) y no para el HEALTHCHECK del contenedor: reiniciar el contenedor no arregla
    una base caída. Sin sesión y sin datos en la respuesta.
    """
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
    except DatabaseError:
        return HttpResponse("sin base", status=503, content_type="text/plain; charset=utf-8")
    return HttpResponse("ok", content_type="text/plain; charset=utf-8")
