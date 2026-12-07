"""System checks de djangom.web para «Mi cuenta» (rutas `urls_cuenta`, nombre `mi_cuenta`).

- djangom_web.E001: «Mi cuenta» escribe por el ejecutor de acciones; sin djangom.acciones instalado, cada guardado truena.
- djangom_web.W001: el límite de intentos de la contraseña actual vive en la caché por defecto. DummyCache no guarda
  nada (sin límite) y LocMemCache cuenta por proceso (con N workers, N veces el límite). Hace falta una caché
  compartida: Redis, Memcached o la de base de datos.
"""

from django.apps import apps
from django.conf import settings
from django.core import checks
from django.urls import NoReverseMatch, reverse

CACHES_LOCALES = (
    "django.core.cache.backends.dummy.DummyCache",
    "django.core.cache.backends.locmem.LocMemCache",
)


def _con_mi_cuenta() -> bool:
    try:
        reverse("mi_cuenta")
    except NoReverseMatch:
        return False
    return True


def revisar_mi_cuenta(app_configs=None, **kwargs):
    if not _con_mi_cuenta():
        return []
    avisos = []
    if not apps.is_installed("djangom.acciones"):
        avisos.append(
            checks.Error(
                "«Mi cuenta» guarda por las acciones web.guardar_mis_datos y web.cambiar_contrasena.",
                hint="Agrega 'djangom.acciones' a INSTALLED_APPS.",
                id="djangom_web.E001",
            )
        )
    backend = getattr(settings, "CACHES", {}).get("default", {}).get("BACKEND", "")
    if backend in CACHES_LOCALES:
        avisos.append(
            checks.Warning(
                f"«Mi cuenta» limita los intentos de la contraseña actual en la caché, y {backend.rpartition('.')[2]} "
                "no la comparte entre procesos (DummyCache ni la guarda).",
                hint="Usa en CACHES['default'] una caché compartida: Redis, Memcached o DatabaseCache.",
                id="djangom_web.W001",
            )
        )
    return avisos
