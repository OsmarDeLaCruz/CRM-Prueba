"""La suite sin djangom.organizacion: para comprobar que el system check llega y lo dice, no un error de import."""

from .settings import *  # noqa: F403

INSTALLED_APPS = [app for app in INSTALLED_APPS if app != "djangom.organizacion"]  # noqa: F405
