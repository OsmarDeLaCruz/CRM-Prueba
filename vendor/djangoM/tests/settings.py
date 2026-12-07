"""Settings mínimos para correr la suite de djangoM sin un proyecto alrededor."""

import os
import tempfile

SECRET_KEY = "solo-para-pruebas"
DEBUG = False
USE_TZ = True
TIME_ZONE = "America/Mexico_City"
LANGUAGE_CODE = "es-mx"
INSTALLED_APPS = [
    "django.contrib.admin",  # solo para cargar el admin.py de los módulos (djangom.catalogo, djangom.contactos)
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "djangom.exportar",
    "djangom.folios",
    "djangom.graficas",
    "djangom.importar",
    "djangom.iconos",
    "djangom.periodo",
    "djangom.permisos",
    "djangom.organizacion",
    "djangom.web",
    "djangom.despliegue",
    "djangom.auditoria",
    "djangom.actividades",
    "djangom.adjuntos",
    "djangom.firmas",
    "djangom.ui",
    "djangom.hoja",
    "djangom.catalogo",
    "djangom.inventario",
    "djangom.contactos",
    "djangom.tablero",
    "djangom.embudo",
    "djangom.servicio",
    "djangom.documentos",
    "djangom.ventas",
    "djangom.pagos",
    "djangom.comisiones",
    "djangom.compras",
    "djangom.proyectos",
    "djangom.gastos",
    "djangom.produccion",
    "djangom.acciones",
    "djangom.automatizaciones",
    "djangom.bandeja",
    "djangom.canal_sms",
    "djangom.canal_telegram",
    "djangom.canal_correo",
    "djangom.canal_web",
    "djangom.meta",
    "djangom.canal_whatsapp",
    "djangom.canal_instagram",
    "djangom.canal_messenger",
    "oauth2_provider",
    "djangom.mcp",
    "djangom.agente",
    "djangom.asistente",
    "djangom.vistas",
    "djangom.paleta",
    "djangom.reportes",
    "djangom.campos",
    "djangom.pos",
    "djangom.portal",
    "djangom.sinconexion",
    "tests.app_prueba",
]
DATABASES = {
    "default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"},
    # Solo para las pruebas con hilos (test_folios): SQLite en memoria comparte caché entre hilos y responde «table is
    # locked» sin esperar, así que la concurrencia real necesita un archivo. IMMEDIATE como en un proyecto real.
    "hilos": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": os.path.join(tempfile.gettempdir(), f"djangom_hilos_{os.getpid()}.sqlite3"),
        "OPTIONS": {"transaction_mode": "IMMEDIATE"},
        "TEST": {
            "NAME": os.path.join(tempfile.gettempdir(), f"djangom_hilos_prueba_{os.getpid()}.sqlite3"),
            "DEPENDENCIES": [],  # sin esto, correr solo las pruebas de hilos falla con «Circular dependency»
        },
    },
}
MIDDLEWARE = [
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
]
ROOT_URLCONF = "tests.urls"
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        # djangom/base.html mínimo para las páginas de los módulos mientras djangom.ui no esté en la suite.
        "DIRS": [os.path.join(os.path.dirname(__file__), "templates")],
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
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
# djangom.importar guarda el archivo validado entre la vista previa y la confirmación en el storage por defecto.
STORAGES = {"default": {"BACKEND": "django.core.files.storage.InMemoryStorage"}}
# djangom.adjuntos registra su módulo de permisos en ready(); en la suite lo registra su prueba, para que las de
# djangom.permisos cuenten solo sus módulos.
STATIC_URL = "/static/"

# Los @flujo de tests/app_prueba/flujos.py no crean sus reglas al migrar la base de pruebas: cada prueba sincroniza.
DJANGOM = {"AUTOMATIZACIONES_FLUJOS_AL_MIGRAR": False}

# djangom.mcp: el servidor de autorización con los ajustes recomendados del módulo.
from djangom.mcp.ajustes import oauth2_provider  # noqa: E402

OAUTH2_PROVIDER = oauth2_provider()

# Con DJANGOM_PG=postgres://usuario@host:puerto/base la suite corre en Postgres, como producción; «hilos» va a una
# segunda base del mismo servidor, porque Postgres sí espera los candados entre conexiones.
if _pg := os.environ.get("DJANGOM_PG"):
    from urllib.parse import unquote, urlsplit

    _url = urlsplit(_pg)

    def _postgres(nombre: str) -> dict:
        return {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": nombre,
            "USER": unquote(_url.username or ""),
            "PASSWORD": unquote(_url.password or ""),
            "HOST": _url.hostname or "",
            "PORT": str(_url.port or ""),
        }

    _base = _url.path.lstrip("/") or "djangom"
    DATABASES = {
        "default": _postgres(_base),
        "hilos": {**_postgres(f"{_base}_hilos"), "TEST": {"NAME": f"test_{_base}_hilos", "DEPENDENCIES": []}},
    }
