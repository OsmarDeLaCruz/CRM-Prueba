from django.apps import AppConfig, apps


class AuditoriaConfig(AppConfig):
    name = "djangom.auditoria"
    label = "djangom_auditoria"
    verbose_name = "Auditoría"
    default_auto_field = "django.db.models.BigAutoField"
    djangom_requiere = {
        "AUDITORIA_MODELOS": "sin él, el historial por acción se lee de cualquier modelo con «auditoria.ver».",
    }

    def ready(self):
        from django.core import checks

        from djangom.conf import ajuste

        from .checks import revisar_admin

        checks.register(revisar_admin, checks.Tags.admin)

        # Módulo de la acción auditoria.historial: un rol sin «ver» aquí no lee historiales por agente. Un proyecto que
        # prefiera colgarlo de un módulo suyo pone AUDITORIA_MODULO y AUDITORIA_REGISTRAR_MODULO=False.
        if apps.is_installed("djangom.permisos") and ajuste("AUDITORIA_REGISTRAR_MODULO", True):
            from djangom import permisos

            permisos.registrar_modulo(ajuste("AUDITORIA_MODULO", "auditoria"), ajuste("AUDITORIA_NOMBRE", "Auditoría"))
