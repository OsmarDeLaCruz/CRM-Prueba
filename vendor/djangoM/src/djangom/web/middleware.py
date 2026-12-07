"""Middleware de djangom.web: NUL en la petición, sesión requerida para fetch y htmx, cambio de contraseña obligatorio,
caché y 405."""

import re
from datetime import timedelta
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import REDIRECT_FIELD_NAME, logout
from django.contrib.auth.middleware import LoginRequiredMiddleware
from django.contrib.auth.signals import user_logged_in
from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import SuspiciousOperation
from django.dispatch import receiver
from django.http import HttpResponse, HttpResponseRedirect, JsonResponse, QueryDict
from django.shortcuts import redirect, resolve_url
from django.urls import Resolver404, get_script_prefix, resolve, reverse
from django.utils import timezone
from django.utils.cache import patch_cache_control

from ..conf import ajuste
from .vistas import CABECERA_SESION, CABECERA_USUARIO, es_htmx, pagina_de_origen, quiere_json, redirigir_htmx

MENSAJE_SESION = "Tu sesión terminó. Vuelve a entrar."
MENSAJE_SESION_HTMX = "Tu sesión terminó. Vuelve a entrar y sigue donde estabas."
MENSAJE_SESION_POST = "Tu sesión terminó y no se guardó lo último que hiciste. Vuelve a entrar y repítelo."


class CaracterNulo(SuspiciousOperation):
    """La petición trae un NUL (`\\x00`): Django responde 400 y lo anota en el logger django.security.CaracterNulo."""


def _con_nulo(datos) -> bool:
    return any("\x00" in llave or any("\x00" in valor for valor in valores) for llave, valores in datos.lists())


class SinNulosMiddleware:
    """400 a una petición con NUL (`%00`) en la ruta, la consulta o el formulario.

    Postgres no acepta NUL en un texto: `?documentos=%00` llegaba al filtro y respondía 500 (cimejal 9c912b8). Cada
    vista tendría que acordarse de limpiarlo; aquí se corta una vez para todas. El formulario de una vista @csrf_exempt
    (webhook, API) no se lee: lo valida ella, y leerlo aquí consumiría el cuerpo crudo que firma.
    Va al principio de MIDDLEWARE, después de SecurityMiddleware.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        if "\x00" in request.path or _con_nulo(request.GET):
            raise CaracterNulo("NUL en la ruta o la consulta.")
        if request.method == "POST" and not getattr(view_func, "csrf_exempt", False) and _con_nulo(request.POST):
            raise CaracterNulo("NUL en el formulario.")
        return None


def ruta_sin_sesion(request) -> bool:
    """La petición va a una ruta que no pide sesión aunque su vista no lleve @login_not_required.

    `DJANGOM["WEB_VISTAS_SIN_SESION"]`: nombres de URL (por defecto login, logout y salud).
    `DJANGOM["WEB_PREFIJOS_SIN_SESION"]`: prefijos de ruta (por defecto STATIC_URL: los estáticos servidos por
    Django en desarrollo). Los archivos subidos (MEDIA) no van aquí por defecto: suelen ser datos privados.
    """
    nombres = ajuste("WEB_VISTAS_SIN_SESION", ("login", "logout", "salud", "salud_base"))
    coincidencia = getattr(request, "resolver_match", None)
    if coincidencia is not None and coincidencia.view_name in nombres:
        return True
    prefijos = ajuste("WEB_PREFIJOS_SIN_SESION", None)
    if prefijos is None:
        prefijos = (settings.STATIC_URL,) if getattr(settings, "STATIC_URL", None) else ()
    return any(prefijo and request.path.startswith(prefijo) for prefijo in prefijos)


def _con_siguiente(url: str, destino: str, campo: str = REDIRECT_FIELD_NAME) -> str:
    """`url` con `?<campo>=<destino>`; sin destino, `url` sola (el login lleva entonces a LOGIN_REDIRECT_URL)."""
    if not destino:
        return url
    consulta = QueryDict(mutable=True)
    consulta[campo] = destino
    return f"{url}?{consulta.urlencode(safe='/')}"


def aviso_de_formulario_perdido(request) -> str:
    """El aviso de un envío que la sesión vencida no dejó guardar, con el nombre del formulario si se conoce.

    `DJANGOM["WEB_FORMULARIOS_SESION"]`: {nombre de URL: frase} o {nombre: (frase, verbo)}, con o sin namespace; p. ej.
    {"pedido_nuevo": ("el pedido nuevo", "captúralo")} da «Tu sesión terminó y no se guardó el pedido nuevo. Vuelve a
    entrar y captúralo de nuevo.». Con solo la frase, «… Vuelve a entrar y repite el envío.». Lo que no esté, el
    genérico. Sin el nombre, quien perdía un pedido no sabía qué tenía que volver a capturar (Creativo 7fc782f).
    """
    coincidencia = getattr(request, "resolver_match", None)
    if coincidencia is None:
        try:
            coincidencia = resolve(request.path_info)
        except Resolver404:
            return MENSAJE_SESION_POST
    formularios = ajuste("WEB_FORMULARIOS_SESION", {})
    frase = formularios.get(coincidencia.view_name, formularios.get(coincidencia.url_name))
    if not frase:
        return MENSAJE_SESION_POST
    if isinstance(frase, str):
        return f"Tu sesión terminó y no se guardó {frase}. Vuelve a entrar y repite el envío."
    frase, verbo = frase
    return f"Tu sesión terminó y no se guardó {frase}. Vuelve a entrar y {verbo} de nuevo."


def respuesta_sin_sesion(request, login_url: str | None = None, campo: str = REDIRECT_FIELD_NAME):
    """Lo que recibe una petición sin sesión, según quién pregunta (ver SesionRequeridaMiddleware). La usan el
    middleware y quien revise la sesión por su cuenta (djangom.permisos), para que las dos respuestas no diverjan."""
    login_url = resolve_url(login_url or settings.LOGIN_URL)
    if not (es_htmx(request) or quiere_json(request)) and request.method in ("GET", "HEAD"):
        return redirect_to_login(request.get_full_path(), login_url, campo)
    login = _con_siguiente(login_url, pagina_de_origen(request), campo)
    if es_htmx(request):
        aviso = MENSAJE_SESION_HTMX if request.method in ("GET", "HEAD") else aviso_de_formulario_perdido(request)
        messages.info(request, aviso, fail_silently=True)
        respuesta = redirigir_htmx(login)
    elif quiere_json(request):
        respuesta = JsonResponse({"ok": False, "error": MENSAJE_SESION, "login": login}, status=401)
    else:
        messages.info(request, aviso_de_formulario_perdido(request), fail_silently=True)
        return redirect(login)
    respuesta[CABECERA_SESION] = "vencida"
    return respuesta


class SesionRequeridaMiddleware(LoginRequiredMiddleware):
    """LoginRequiredMiddleware de Django que sabe responderle a fetch y a htmx, y no pierde a dónde volver.

    - fetch que pide JSON (cimejal D1): 401 `{"ok": false, "error", "login"}`. Con el 302, fetch seguía la redirección
      hasta el login (200, HTML) y el cliente lo tomaba como éxito: decía «guardado» sin haber guardado nada.
    - htmx (Creativo H37): 204 con HX-Redirect al login. Con el 302, htmx pintaba el login dentro del fragmento que
      iba a reemplazar (una fila, un tablero). HX-Redirect hace que el navegador cambie de página.
    - formulario normal por POST (Creativo N36): con next a la URL del POST, al entrar el navegador hacía GET ahí y
      mostraba un 405 en blanco, sin decir que no se guardó. Vuelve a la pantalla del formulario y lo avisa.
    - navegación por GET: la redirección de Django, con next a la página pedida.

    En los tres primeros casos `next` es la página que se tenía abierta (`pagina_de_origen`: HX-Current-URL o
    Referer del mismo sitio), no el endpoint de la acción. Sin una confiable, el login va sin next.
    Las rutas de `ruta_sin_sesion` pasan sin sesión, además de las vistas con @login_not_required.
    """

    def process_view(self, request, view_func, view_args, view_kwargs):
        if ruta_sin_sesion(request):
            return None
        return super().process_view(request, view_func, view_args, view_kwargs)

    def handle_no_permission(self, request, view_func):
        if not (es_htmx(request) or quiere_json(request)) and request.method in ("GET", "HEAD"):
            # La de Django: además decide si next va absoluto cuando el login vive en otro dominio.
            return super().handle_no_permission(request, view_func)
        campo = self.get_redirect_field_name(view_func) or REDIRECT_FIELD_NAME
        return respuesta_sin_sesion(request, self.get_login_url(view_func), campo)


# --- Plazo absoluto de la sesión (Creativo 13ad377) ------------------------------------------------

SESION_INICIO = "djangom:sesion_inicio"


def _plazo_absoluto() -> timedelta | None:
    """`DJANGOM["WEB_SESION_ABSOLUTA_HORAS"]`: horas desde el login tras las que la sesión se cierra aunque se use.
    Por defecto None: apagado, la sesión dura lo que diga SESSION_COOKIE_AGE desde la última escritura."""
    horas = ajuste("WEB_SESION_ABSOLUTA_HORAS", None)
    return timedelta(hours=float(horas)) if horas else None


@receiver(user_logged_in, dispatch_uid="djangom_web_sesion_absoluta")
def marcar_inicio_de_sesion(sender, request=None, user=None, **kwargs):
    """Anota la hora del login y fija el vencimiento a una fecha: con solo la edad de la cookie, cada escritura a la
    sesión (un filtro guardado, un aviso) la correría hacia adelante."""
    sesion = getattr(request, "session", None)
    plazo = _plazo_absoluto()
    if sesion is None or plazo is None:
        return
    ahora = timezone.now()
    sesion[SESION_INICIO] = ahora.timestamp()
    sesion.set_expiry(ahora + plazo)


class SesionAbsolutaMiddleware:
    """Cierra la sesión pasadas WEB_SESION_ABSOLUTA_HORAS desde el login, aunque haya actividad (requisito de Creativo).

    El vencimiento con fecha de la señal ya lo cumple con las sesiones en base o en caché; esto lo garantiza también
    con sesiones en cookie firmada y con un vencimiento que otro código haya cambiado. Una sesión abierta antes de
    activar el ajuste empieza a contar en su siguiente petición. Al cerrarla sigue SesionRequeridaMiddleware, que
    responde a fetch, htmx o navegación como a cualquier sesión vencida: va justo antes de ella.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        plazo = _plazo_absoluto()
        # Las vistas sin login no leen la sesión: /salud/ responde aunque la base esté caída (cimejal n=45).
        if plazo is None or getattr(view_func, "login_required", True) is False or ruta_sin_sesion(request):
            return None
        if not request.user.is_authenticated:
            return None
        ahora = timezone.now().timestamp()
        inicio = request.session.get(SESION_INICIO)
        if not isinstance(inicio, (int, float)):
            request.session[SESION_INICIO] = ahora
        elif ahora - inicio > plazo.total_seconds():
            logout(request)
        return None


# --- Cambio de contraseña obligatorio (cimejal M17) -------------------------------------------------

MENSAJE_CONTRASENA = "Cambia tu contraseña temporal para seguir."


def _vista_de(request, ruta: str) -> str | None:
    """Nombre de URL de `ruta` (la de pagina_de_origen, que trae el prefijo del sitio si lo hay), o None."""
    camino = urlsplit(ruta).path
    prefijo = get_script_prefix()
    if prefijo != "/" and camino.startswith(prefijo):
        camino = "/" + camino[len(prefijo) :]
    try:
        return resolve(camino, getattr(request, "urlconf", None)).view_name
    except Resolver404:
        return None


class CambioDeContrasenaMiddleware:
    """Con una contraseña temporal (djangom.web.contrasena_temporal), toda página lleva a «Cambiar mi contraseña»
    hasta cambiarla. A un fetch le responde 401 JSON y a htmx un HX-Redirect, como a una sesión vencida: el JS de djangom.ui avisa
    y manda a `login` (aquí, la página de cambio), volviendo después a la misma página.

    Lo que se pide desde una página que sí se puede abrir (la de cambio, con una campanita o un sondeo en su marco) no
    manda a ningún lado: htmx y el JS de djangom.ui navegarían a la página en la que ya están, en bucle y con el next
    anidado en cada vuelta (coebsa, 2026-11-26). Un GET de htmx recibe 204 sin HX-Redirect y no pinta nada; lo demás,
    403 JSON con el aviso y `X-CRM-Error: contrasena`, que la cola de djangom.sinconexion trata como sesión: el pendiente
    espera y sube al cambiarla.

    `DJANGOM["WEB_URL_CAMBIAR_CONTRASENA"]`: nombre de URL de la página de cambio (la pone el proyecto; por defecto
    "cambiar_contrasena"). `DJANGOM["WEB_VISTAS_SIN_CAMBIO"]`: lo que sí se puede abrir con la marca (por defecto la
    página de cambio y logout). Tampoco se desvían las rutas sin sesión (`ruta_sin_sesion`, @login_not_required).

    La marca viaja en la sesión (la pone la señal de login a partir de ContrasenaTemporal): sin consultas.
    Va después de SesionRequeridaMiddleware (y de AxesMiddleware si se usa).
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        from .contrasena_temporal import SESION_CONTRASENA_TEMPORAL

        # Primero las vistas sin login (entrar, salud, una API): ni la sesión se lee. Leerla con una cookie que no está
        # en la caché consulta la base, y /salud/ promete responder sin ella aunque la base esté caída (cimejal n=45).
        if getattr(view_func, "login_required", True) is False or ruta_sin_sesion(request):
            return None
        sesion = getattr(request, "session", None)
        if sesion is None or not sesion.get(SESION_CONTRASENA_TEMPORAL):
            return None
        if not request.user.is_authenticated:
            return None
        nombre = ajuste("WEB_URL_CAMBIAR_CONTRASENA", "cambiar_contrasena")
        permitidas = ajuste("WEB_VISTAS_SIN_CAMBIO", (nombre, "logout"))
        coincidencia = getattr(request, "resolver_match", None)
        if coincidencia is not None and coincidencia.view_name in permitidas:
            return None
        if es_htmx(request) or quiere_json(request):
            volver_a = pagina_de_origen(request)
            if volver_a and _vista_de(request, volver_a) in permitidas:
                if es_htmx(request) and request.method in ("GET", "HEAD"):
                    return HttpResponse(status=204)
                respuesta = JsonResponse({"ok": False, "error": MENSAJE_CONTRASENA}, status=403)
                respuesta["X-CRM-Error"] = "contrasena"
                return respuesta
        else:
            volver_a = request.get_full_path() if request.method == "GET" else ""
        destino = _con_siguiente(reverse(nombre), "" if volver_a == "/" else volver_a)
        if es_htmx(request):
            messages.info(request, MENSAJE_CONTRASENA, fail_silently=True)
            return redirigir_htmx(destino)
        if quiere_json(request):
            return JsonResponse({"ok": False, "error": MENSAJE_CONTRASENA, "login": destino}, status=401)
        return redirect(destino)


# --- Respuestas ------------------------------------------------------------------------------------


class SoloPostAPantallaMiddleware:
    """Un GET a una URL que solo guarda (@require_POST) vuelve a la pantalla de su registro en vez de un 405 en blanco.

    Llegaban ahí recargando o dando Enter en la barra tras un error 422 (/pedidos/7/pago/), con «Volver a cargar» de
    la página vencida o con un next viejo del login. Chrome mostraba «HTTP ERROR 405», en inglés y sin salida
    (Creativo H07, N36). La pantalla es el ancestro más cercano que existe y termina en un id
    (/pedidos/7/pago/ → /pedidos/7/; /clientes/3/contacto/9/borrar/ → /clientes/3/), o una sección de un solo tramo
    (/produccion/). Si no hay, la raíz. htmx tiene su propio aviso de error: a él se le deja el 405.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        respuesta = self.get_response(request)
        if respuesta.status_code != 405 or request.method != "GET" or es_htmx(request):
            return respuesta
        return HttpResponseRedirect(self._pantalla_de(request.path))

    @staticmethod
    def _pantalla_de(ruta: str) -> str:
        tramos = [t for t in ruta.split("/") if t]
        for n in range(len(tramos) - 1, 0, -1):
            if n > 1 and not re.fullmatch(r"[0-9]+", tramos[n - 1]):
                continue
            candidata = "/" + "/".join(tramos[:n]) + "/"
            try:
                resolve(candidata)
            except Resolver404:
                continue
            return candidata
        return "/"


class QuienRespondeMiddleware:
    """A una petición de htmx o fetch con sesión le pone X-CRM-Usuario: el pk de quien la atendió.

    Una pestaña cargada como Ana sigue diciendo «Ana» en su data-usuario aunque en otra pestaña ya haya entrado Sofía.
    El diálogo que pedía esa pestaña lo servía la sesión de Sofía, con su token CSRF, y app.js le recuperaba el
    borrador de Ana: se guardaba a nombre de Sofía (Creativo F03). borradores.js compara esta cabecera con el data-usuario de
    la página y, si no coinciden, recarga en vez de pintar el fragmento.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        respuesta = self.get_response(request)
        usuario = getattr(request, "user", None)
        if (es_htmx(request) or quiere_json(request)) and usuario is not None and usuario.is_authenticated:
            respuesta[CABECERA_USUARIO] = str(usuario.pk)
        return respuesta


class SinCacheMiddleware:
    """Ninguna respuesta con sesión se guarda en la caché del navegador ni en la de «Atrás» (bfcache).

    Sin esto, tras cerrar sesión en una PC compartida, «Atrás» mostraba páginas con datos sin preguntar al servidor
    (Creativo H36). Con no-store, «Atrás» vuelve a pedir la página y termina en el login.
    Las vistas sin login (salud, una API) no leen la sesión: con la base caída, /salud/ debe seguir respondiendo.
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        respuesta = self.get_response(request)
        coincidencia = getattr(request, "resolver_match", None)
        if coincidencia is not None and getattr(coincidencia.func, "login_required", True) is False:
            return respuesta
        usuario = getattr(request, "user", None)
        if usuario is not None and usuario.is_authenticated:
            patch_cache_control(respuesta, no_store=True, no_cache=True, must_revalidate=True, private=True)
        return respuesta
