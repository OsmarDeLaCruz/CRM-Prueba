"""Ajustes del CRM/ERP de COEBSA. Lo que cambia entre local y producción sale del entorno.

Sin variables se arranca en local: DEBUG encendido, SQLite en db.sqlite3 y una SECRET_KEY de desarrollo.
Con DEBUG=0, faltar SECRET_KEY, DOMINIO o DATABASE_URL detiene el arranque (djangom.despliegue).
"""

import importlib.util
import os
from pathlib import Path

from djangom.despliegue import base_de_datos, cache
from djangom.despliegue.ajustes import seguridad

BASE_DIR = Path(__file__).resolve().parent.parent

DEBUG = os.environ.get("DEBUG", "1").strip().lower() in {"1", "true", "si", "sí", "yes"}

# djangoM toma la falta de DEBUG como producción; aquí la falta es local, así que se le pasa explícito.
# En Render, el dominio público llega en RENDER_EXTERNAL_HOSTNAME si no se definió DOMINIO (p. ej. uno propio).
_entorno = {**os.environ, "DEBUG": "1" if DEBUG else "0"}
if not _entorno.get("DOMINIO", "").strip() and _entorno.get("RENDER_EXTERNAL_HOSTNAME"):
    _entorno["DOMINIO"] = _entorno["RENDER_EXTERNAL_HOSTNAME"]
globals().update(seguridad(_entorno))

# djangom.formato, djangom.sat y djangom.impuestos son paquetes de Python sin app: se importan, no se instalan.
INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "djangom.web",
    "djangom.ui",
    "djangom.iconos",
    "djangom.auditoria",
    "djangom.folios",
    "djangom.permisos",
    "djangom.acciones",
    "djangom.exportar",
    "djangom.importar",
    "djangom.periodo",
    "djangom.graficas",
    "djangom.tablero",
    "djangom.actividades",
    "djangom.adjuntos",
    "djangom.contactos",
    "djangom.catalogo",
    "djangom.inventario",
    "djangom.documentos",
    # Desde djangoM 0.9 la exigen ventas, compras y pagos (djangom_organizacion.E001). Sin organizaciones no cambia nada
    # a la vista; las razones sociales de COEBSA siguen en nucleo.RazonSocial.
    "djangom.organizacion",
    "djangom.ventas",
    "djangom.embudo",
    "djangom.pagos",
    "djangom.compras",
    "djangom.vistas",
    "djangom.paleta",
    # El asistente de análisis (Reportes › Asistente): el bucle de agente y el chat. Ver DJANGOM["ASISTENTE_*"].
    "djangom.agente",
    "djangom.asistente",
    # nucleo va al final: su ready() declara los módulos y roles de COEBSA y reemplaza el módulo «inventario» de djangoM.
    "nucleo",
    # Áreas, en el orden de sus dependencias (las FK solo van hacia atrás): docs/arquitectura-datos.md.
    "comercial",
    "operacion",
    "almacen",
    "abasto",
    "finanzas",
    "catalogos",
    "reportes",
    # Después de nucleo: desde djangoM 0.11 trae su propio sembrar_demo (DJANGOM["DEMO_SEMBRADORES"]) y Django usa el
    # comando de la primera app que lo tenga; así sigue mandando el de nucleo. Solo aporta comandos, sin modelos.
    "djangom.despliegue",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    # Sirve los estáticos desde gunicorn (en Render no hay nginx delante); se activa solo si whitenoise está instalado.
    *(["whitenoise.middleware.WhiteNoiseMiddleware"] if importlib.util.find_spec("whitenoise") else []),
    "djangom.web.middleware.SinNulosMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "nucleo.ajustes.AjustesMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "djangom.web.middleware.SinCacheMiddleware",
    "djangom.web.middleware.QuienRespondeMiddleware",
    "djangom.web.middleware.SoloPostAPantallaMiddleware",
    "djangom.web.middleware.SesionRequeridaMiddleware",
    "djangom.web.middleware.CambioDeContrasenaMiddleware",
]

CSRF_FAILURE_VIEW = "djangom.web.vistas.csrf_fallo"

ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        # Antes que las de las apps: djangom.web va primero y si no su login le gana al de COEBSA.
        "DIRS": [BASE_DIR / "config" / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "djangom.ui.contexto.ui",
                "djangom.permisos.contexto.permisos",
                "nucleo.contexto.marco",
            ],
        },
    },
]

# SQLite local con transaction_mode IMMEDIATE (lo exige djangom.folios); DATABASE_URL=postgres://… en producción.
DATABASES = base_de_datos({"DEBUG": "1" if DEBUG else "0", **os.environ}, BASE_DIR)

# Caché compartida por los workers de gunicorn (archivos en CACHE_DIR; Redis con REDIS_URL) y sesiones cached_db. Con
# ella cuentan entre workers los intentos de contraseña y el tope del formulario público de levantamientos, y se
# enciende la caché de permisos de djangoM. En el servidor, desplegar.sh pone CACHE_DIR=/srv/coebsa/datos/cache; en
# local, una por checkout: cada worktree tiene su base, y la caché de permisos va por pk de usuario (en /tmp la
# compartirían, y es una ruta que otro usuario puede crear antes para plantar pickle). Con `manage.py test`, LocMem.
globals().update(cache({"CACHE_DIR": str(BASE_DIR / ".cache-django"), **os.environ}))

# Un acoplamiento admite hasta comercial.forms_cotizaciones.MAX_COMPONENTES filas de 11 campos; el default de 1000
# respondería 400 y perdería lo capturado a las ~90 filas.
DATA_UPLOAD_MAX_NUMBER_FIELDS = 6000

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LANGUAGE_CODE = "es-mx"
# Traducciones propias para lo que el catálogo de Django aún no trae (locale/es).
LOCALE_PATHS = [BASE_DIR / "locale"]
TIME_ZONE = "America/Mexico_City"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = Path(os.environ.get("STATIC_ROOT", BASE_DIR / "staticfiles"))
# Logos de las razones sociales.
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"
        if not DEBUG and importlib.util.find_spec("whitenoise")
        else "django.contrib.staticfiles.storage.StaticFilesStorage"
    },
}
MEDIA_URL = "media/"
MEDIA_ROOT = Path(os.environ.get("MEDIA_ROOT", BASE_DIR / "media"))

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

LOGIN_URL = "login"
LOGIN_REDIRECT_URL = "inicio"
LOGOUT_REDIRECT_URL = "login"

EMAIL_HOST = os.environ.get("EMAIL_HOST", "").strip()
if EMAIL_HOST:
    EMAIL_BACKEND = "django.core.mail.backends.smtp.EmailBackend"
    EMAIL_PORT = int(os.environ.get("EMAIL_PORT", "587"))
    EMAIL_HOST_USER = os.environ.get("EMAIL_HOST_USER", "")
    EMAIL_HOST_PASSWORD = os.environ.get("EMAIL_HOST_PASSWORD", "")
    EMAIL_USE_TLS = os.environ.get("EMAIL_USE_TLS", "1").strip().lower() in {"1", "true", "si", "sí", "yes"}
    EMAIL_TIMEOUT = 30
elif DEBUG:
    EMAIL_BACKEND = "django.core.mail.backends.console.EmailBackend"
else:
    EMAIL_BACKEND = "django.core.mail.backends.filebased.EmailBackend"
    EMAIL_FILE_PATH = Path(os.environ.get("EMAIL_FILE_PATH", BASE_DIR / "correos"))
DEFAULT_FROM_EMAIL = os.environ.get("DEFAULT_FROM_EMAIL", "COEBSA <no-responder@coebsa.com>")

DJANGOM = {
    "PLANTILLA_BASE": "nucleo/base.html",
    "PERMISOS_PLANTILLA_403": "nucleo/403.html",
    "CONTACTOS_NOMBRE": "Clientes",
    "EMBUDO_NOMBRE": "CRM",
    # Cada PDF de djangoM sale con la razón social de su documento; el global queda de respaldo.
    "DOCUMENTOS_EMISOR_DE": "nucleo.emisor.emisor_de_documento",
    "DOCUMENTOS_EMISOR": {"nombre": "COEBSA", "razon_social": "Conexiones, Equipos y Bombas, S.A. de C.V."},
    # El folio que ve el cliente vive en comercial.Cotizacion (38551, 38551-V2); el de la venta de djangoM es interno.
    "VENTAS_PREFIJO_COTIZACION": "VTA-",
    "VENTAS_VIGENCIA_DIAS": 7,
    # COEBSA aparta por partida según la acción de conversión (almacen.Apartado), no la venta entera.
    "VENTAS_INVENTARIO": False,
    "EMBUDO_MONEDAS": ["MXN", "USD", "EUR"],
    "ACTIVIDADES_TIPOS": [
        ("llamada", "Llamada"), ("correo", "Correo"), ("visita", "Visita"), ("whatsapp", "WhatsApp"),
        ("nota", "Nota"), ("tarea", "Tarea"),
    ],
    "ACTIVIDADES_TIPO_DEFECTO": "llamada",
    "ADJUNTOS_MODELOS": [
        "djangom_embudo.oportunidad", "djangom_contactos.contacto", "djangom_catalogo.producto",
        "comercial.levantamiento", "comercial.cotizacion", "operacion.ordentrabajo", "operacion.equipo",
        "operacion.remision", "abasto.solicitudcompra", "djangom_compras.facturaproveedor",
    ],
    # Lo de djangoM más el XML del CFDI de las facturas de proveedor (Compras › Facturas).
    "ADJUNTOS_EXTENSIONES": ["pdf", "jpg", "jpeg", "png", "gif", "webp", "heic", "doc", "docx", "xls", "xlsx", "csv",
                             "txt", "zip", "xml"],
    # Asistente de análisis. Sin llave la pantalla avisa que no está configurado y no llama a la API.
    "ANTHROPIC_API_KEY": os.environ.get("ANTHROPIC_API_KEY", ""),
    "ASISTENTE_MODELO": "rapido",
    # El módulo «asistente» lo registra nucleo.roles con la matriz de COEBSA (solo roles con Reportes).
    "ASISTENTE_PERMISOS": False,
    "ASISTENTE_SISTEMA": (
        "Trabajas para COEBSA, distribuidor de bombas y refacciones con taller de ensamble y reparación en "
        "Guadalajara. Opera con tres razones sociales: COEBSA, CDM Pumps e IFB; cuando una cifra dependa de la "
        "empresa, dilo, y si la persona no la nombra, consulta todas. Los montos son pesos mexicanos (MXN) sin IVA "
        "salvo que la herramienta diga otra cosa; avisa cuando un monto venga con IVA o en otra moneda. Solo das "
        "cifras que devolvieron las herramientas: no inventes, no estimes ni completes datos que no tienes; si no "
        "hay datos, dilo. Eres de solo lectura: no puedes crear, editar ni borrar nada; si te lo piden, explica que "
        "se hace en la pantalla correspondiente. Para periodos usa un mes específico o un rango de fechas, nunca "
        "«los últimos N días». Para ventas, forecast, existencias y cotizaciones por vencer, empieza por las "
        "herramientas «reportes.*»."
    ),
    # Solo lectura para todo agente: el CRM no expone acciones que escriben a ninguna vía (asistente, MCP, REST).
    # Cerrarlo aquí también es lo que pide verificar_produccion (sin el ajuste, el alcance queda abierto).
    # Solo las acciones de reportes de coebsa: las de lectura nativas de djangoM no conocen el «solo lo propio» ni las
    # banderas de forecast de coebsa (consejo 2026-11-03).
    "ACCIONES_AGENTES": {"ver": ["reportes.*"], "mover": [], "efectos": ["lee"]},
    # Y el alcance propio del asistente, por si un día se abre el global para otra vía: sigue en solo lectura.
    "ASISTENTE_ALCANCE": {"ver": ["reportes.*"], "mover": [], "efectos": ["lee"]},
}
# djangoM 0.10 exige además el permiso de un solo módulo dueño por modelo (si no lo resuelve, 404). En coebsa el dueño
# depende de la fila (un contacto es de «clientes», de «proveedores» o de ambos) y esa regla ya la aplican, en todas las
# rutas de adjuntos y en /media/, nucleo.urls_adjuntos y nucleo.media con nucleo.adjuntos. A djangoM se le da el
# módulo «adjuntos», que es lo que revisaba antes. Los agentes no llegan a las acciones de adjuntos (ACCIONES_AGENTES).
DJANGOM["ADJUNTOS_MODULO_POR_MODELO"] = dict.fromkeys(DJANGOM["ADJUNTOS_MODELOS"], "adjuntos")
