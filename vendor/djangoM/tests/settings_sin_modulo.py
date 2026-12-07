"""La suite sin un módulo (DJANGOM_SIN_MODULO): para comprobar que uno funciona sin otro que es opcional para él.

Sin migraciones, que crear las tablas directo baja de minuto y medio a segundos por proceso.
"""

import os

from .settings import *  # noqa: F403

INSTALLED_APPS = [app for app in INSTALLED_APPS if app != os.environ["DJANGOM_SIN_MODULO"]]  # noqa: F405


class _SinMigraciones:
    def __contains__(self, _app):
        return True

    def __getitem__(self, _app):
        return None


MIGRATION_MODULES = _SinMigraciones()
