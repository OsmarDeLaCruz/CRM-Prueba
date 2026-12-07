"""Settings de $paquete. Producción sale del entorno (djangom.despliegue); en local, DEBUG=1.

Con DEBUG distinto de 1 es producción y faltar SECRET_KEY, DOMINIO o DATABASE_URL detiene el arranque.
Plantillas de despliegue (Dockerfile, entrypoint, .env.ejemplo, CI): `python manage.py djangom_desplegar_plantillas .`
"""

import importlib.util
import os
from pathlib import Path

from djangom.despliegue import almacenamiento, base_de_datos, cache, registro, seguridad

BASE_DIR = Path(__file__).resolve().parent.parent

globals().update(seguridad(os.environ))
globals().update(cache(os.environ))
DATABASES = base_de_datos(os.environ, BASE_DIR)
STORAGES = almacenamiento(os.environ)
LOGGING = registro(os.environ)

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "djangom.ui",
    "djangom.web",
    "djangom.acciones",
    "djangom.periodo",
    "djangom.permisos",
    "djangom.folios",
    "djangom.hoja",
    "djangom.despliegue",
$apps_extra]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.csp.ContentSecurityPolicyMiddleware",
    "djangom.web.middleware.SinNulosMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "djangom.web.middleware.SinCacheMiddleware",
    "djangom.web.middleware.QuienRespondeMiddleware",
    "djangom.web.middleware.SoloPostAPantallaMiddleware",
    "djangom.web.middleware.SesionRequeridaMiddleware",
$middleware_extra    "djangom.web.middleware.CambioDeContrasenaMiddleware",
]
if importlib.util.find_spec("whitenoise"):
    MIDDLEWARE.insert(2, "whitenoise.middleware.WhiteNoiseMiddleware")

ROOT_URLCONF = "$paquete.urls"
WSGI_APPLICATION = "$paquete.wsgi.application"
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.template.context_processors.csp",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "djangom.permisos.contexto.permisos",
            ],
        },
    },
]
CSRF_FAILURE_VIEW = "djangom.web.vistas.csrf_fallo"
LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "inicio"

LANGUAGE_CODE = "es-mx"
TIME_ZONE = "America/Mexico_City"
USE_I18N = True
USE_TZ = True
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
MEDIA_URL = "media/"
MEDIA_ROOT = BASE_DIR / "media"

# Ajustes de djangom (djangom.conf.ajuste). Una llave en None la pide una app instalada y hay que llenarla
# (PROYECTO): mientras siga en None, `manage.py djangom_check` falla.
DJANGOM = {
$djangom_llaves}
