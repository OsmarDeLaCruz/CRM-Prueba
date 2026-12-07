"""Proyecto de carga: todos los módulos de djangoM con los settings de producción de djangom.despliegue.

Es lo que armaría un CRM nuevo, sin marca, para medir cada módulo con volumen y usuarios reales.
Corre solo dentro de herramientas/carga (compose.yml); las variables llegan del entorno del contenedor.
"""

import os
from pathlib import Path

from djangom.despliegue import base_de_datos, cache, registro, seguridad

BASE_DIR = Path(__file__).resolve().parent.parent

globals().update(seguridad(os.environ))
globals().update(cache(os.environ))
DATABASES = base_de_datos(os.environ, BASE_DIR)
LOGGING = registro(os.environ)

INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "djangom.web",
    "djangom.despliegue",
    "djangom.ui",
    "djangom.iconos",
    "djangom.periodo",
    "djangom.graficas",
    "djangom.permisos",
    "djangom.auditoria",
    "djangom.folios",
    "djangom.exportar",
    "djangom.importar",
    "djangom.hoja",
    "djangom.tablero",
    "djangom.documentos",
    "djangom.actividades",
    "djangom.adjuntos",
    "djangom.contactos",
    "djangom.catalogo",
    "djangom.inventario",
    "djangom.embudo",
    "djangom.ventas",
    "djangom.pagos",
    "djangom.compras",
    "djangom.acciones",
    "djangom.automatizaciones",
    "carga",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "carga.urls"
WSGI_APPLICATION = "carga.wsgi.application"
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "djangom.ui.contexto.ui",
            ]
        },
    }
]

LANGUAGE_CODE = "es-mx"
TIME_ZONE = "America/Mexico_City"
USE_TZ = True
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
STATIC_URL = "/static/"
STATIC_ROOT = os.environ.get("STATIC_ROOT_CARGA") or BASE_DIR / "staticfiles"
MEDIA_ROOT = os.environ.get("MEDIA_ROOT_CARGA") or BASE_DIR / "media"
LOGIN_URL = "/entrar/"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}

# Cada módulo agrega aquí lo que su proyecto real configuraría (ver carga/siembra/<modulo>.py).
DJANGOM = {
    "ADJUNTOS_MODELOS": ["djangom_contactos.contacto", "djangom_embudo.oportunidad"],
    "ACTIVIDADES_MODELOS": ["djangom_contactos.contacto", "djangom_embudo.oportunidad"],
    "AUTOMATIZACIONES_EN_LINEA": True,
    "AUTOMATIZACIONES_MODELOS_FECHA": {"djangom_contactos.contacto": "contactos"},
}
