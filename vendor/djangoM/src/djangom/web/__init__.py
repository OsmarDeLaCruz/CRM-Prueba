"""Vistas base, respuestas a fetch/htmx con errores por campo, middleware de sesión y piezas de seguridad.

App de Django (`djangom.web`, label `djangom_web`): trae el modelo ContrasenaTemporal, las plantillas de error y de
login (clases `dm-`, sin marca; el proyecto las reemplaza poniendo las suyas antes en TEMPLATES) y la vista de salud.
Unifica lo probado en dos CRM: cimejal (fetch con JSON) y Creativo (htmx).

    INSTALLED_APPS = [..., "djangom.web"]
    MIDDLEWARE = [
        "django.middleware.security.SecurityMiddleware",
        "djangom.web.middleware.SinNulosMiddleware",   # 400 con NUL (%00) en vez del 500 de Postgres
        ...,
        "django.contrib.messages.middleware.MessageMiddleware",
        "djangom.web.middleware.SinCacheMiddleware",
        "djangom.web.middleware.QuienRespondeMiddleware",
        "djangom.web.middleware.SoloPostAPantallaMiddleware",
        "djangom.web.middleware.SesionAbsolutaMiddleware",   # solo con WEB_SESION_ABSOLUTA_HORAS
        "djangom.web.middleware.SesionRequeridaMiddleware",
        # "axes.middleware.AxesMiddleware",  (opcional, ver djangom.web.seguridad)
        "djangom.web.middleware.CambioDeContrasenaMiddleware",
    ]
    CSRF_FAILURE_VIEW = "djangom.web.vistas.csrf_fallo"
    urlpatterns = [path("", include("djangom.web.urls")), ...]   # /salud/ y /salud/base/
    urlpatterns += [path("cuenta/", include("djangom.web.urls_cuenta"))]   # opcional: «Mi cuenta» y su contraseña

Ajustes (`DJANGOM`): WEB_VISTAS_SIN_SESION, WEB_PREFIJOS_SIN_SESION, WEB_URL_CAMBIAR_CONTRASENA,
WEB_VISTAS_SIN_CAMBIO, WEB_PROXIES_DE_CONFIANZA, WEB_SESION_ABSOLUTA_HORAS, WEB_FORMULARIOS_SESION, WEB_CUENTA_INTENTOS,
WEB_CUENTA_PAUSA_MINUTOS. Cada uno se documenta donde se lee.

Un endpoint que lee el cuerpo crudo (API, webhook) usa `leer_cuerpo(request, maximo)` y no `request.body`: con
`Transfer-Encoding: chunked` bajo gunicorn, `request.body` sale vacío.
"""

from .cuerpo import leer_cuerpo

__all__ = ["leer_cuerpo"]
