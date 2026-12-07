from django.apps import AppConfig


class CanalCorreoConfig(AppConfig):
    name = "djangom.canal_correo"
    label = "djangom_canal_correo"
    verbose_name = "Canal de correo"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from djangom import permisos
        from djangom.bandeja import canales

        from .canal import CanalCorreo

        canales.registrar(CanalCorreo)
        permisos.heredar_alcance(self.get_model("Supresion"), "bandeja")
        permisos.heredar_alcance(self.get_model("CorreoIgnorado"), "bandeja")
