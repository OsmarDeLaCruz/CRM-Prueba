from django.apps import AppConfig

from djangom.conf import ajuste

# «ver»: el historial propio; «editar»: escribirle al asistente, aprobar desde el chat y borrar conversaciones.
MODULO = "asistente"


def registrar_permisos() -> None:
    """Registra el módulo «asistente». Corre en ready() salvo con DJANGOM["ASISTENTE_PERMISOS"] = False; el proyecto
    puede llamarla desde su ready() con su propia entrada de menú."""
    from djangom import permisos

    permisos.registrar_modulo(MODULO, "Asistente")


class AsistenteConfig(AppConfig):
    name = "djangom.asistente"
    label = "djangom_asistente"
    verbose_name = "Asistente"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        if ajuste("ASISTENTE_PERMISOS", True):
            registrar_permisos()
