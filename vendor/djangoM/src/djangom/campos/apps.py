from django.apps import AppConfig


def modulo() -> str:
    from djangom.conf import ajuste

    return ajuste("CAMPOS_MODULO", "campos")


class CamposConfig(AppConfig):
    name = "djangom.campos"
    label = "djangom_campos"
    verbose_name = "Campos personalizados"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from djangom import permisos
        from djangom.conf import ajuste

        from . import registro

        # Módulo «campos»: ver las definiciones y administrarlas. Escribir un valor no pasa por aquí: lleva el permiso
        # del registro destino.
        if ajuste("CAMPOS_REGISTRAR_MODULO", True):
            permisos.registrar_modulo(modulo(), ajuste("CAMPOS_NOMBRE", "Campos personalizados"))
        registro.conectar_checks()
