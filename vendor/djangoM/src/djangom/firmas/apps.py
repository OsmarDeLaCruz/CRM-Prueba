from django.apps import AppConfig


class FirmasConfig(AppConfig):
    name = "djangom.firmas"
    label = "djangom_firmas"
    verbose_name = "Firmas"
    default_auto_field = "django.db.models.BigAutoField"
    djangom_requiere = {
        "FIRMAS_MODELOS": "qué modelos admiten firma; sin él, ninguno.",
        "FIRMAS_ROLES": "quién firma («cliente», «responsable»); sin él, no se puede firmar.",
    }

    def ready(self):
        from django.core import checks

        from djangom import permisos
        from djangom.conf import ajuste

        from .checks import revisar_cache, revisar_ganchos

        checks.register(revisar_cache, checks.Tags.security)
        checks.register(revisar_ganchos)

        # Módulo de permisos «firmas» (ver: consultar y verificar; editar: firmar). Un proyecto que prefiera colgarlo de
        # un módulo suyo pone FIRMAS_MODULO con esa clave y FIRMAS_REGISTRAR_MODULO=False.
        if ajuste("FIRMAS_REGISTRAR_MODULO", True):
            permisos.registrar_modulo(ajuste("FIRMAS_MODULO", "firmas"), ajuste("FIRMAS_NOMBRE", "Firmas"))
