from django.apps import AppConfig


class AdjuntosConfig(AppConfig):
    name = "djangom.adjuntos"
    label = "djangom_adjuntos"
    verbose_name = "Adjuntos"
    default_auto_field = "django.db.models.BigAutoField"
    djangom_requiere = {"ADJUNTOS_MODELOS": "qué modelos admiten adjuntos; sin él, ninguno."}

    def ready(self):
        from djangom import permisos
        from djangom.conf import ajuste

        # Módulo de permisos «adjuntos» (ver: abrir y descargar; editar: subir, reemplazar y archivar). Un proyecto que
        # prefiera colgarlo de un módulo suyo pone ADJUNTOS_MODULO con esa clave y ADJUNTOS_REGISTRAR_MODULO=False.
        if ajuste("ADJUNTOS_REGISTRAR_MODULO", True):
            permisos.registrar_modulo(ajuste("ADJUNTOS_MODULO", "adjuntos"), ajuste("ADJUNTOS_NOMBRE", "Adjuntos"))
