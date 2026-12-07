from django.apps import AppConfig

from djangom.conf import ajuste

MODULO = "folios"


def registrar_permisos() -> None:
    """Registra el módulo «folios» (sin entrada de menú) para que sus acciones tengan permiso. Corre en ready() salvo
    con DJANGOM["FOLIOS_PERMISOS"] = False; el proyecto puede llamarla desde su propio ready()."""
    from djangom import permisos

    permisos.registrar_modulo(MODULO, "Folios")


class FoliosConfig(AppConfig):
    name = "djangom.folios"
    label = "djangom_folios"
    verbose_name = "Folios"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        if ajuste("FOLIOS_PERMISOS", True):
            registrar_permisos()
