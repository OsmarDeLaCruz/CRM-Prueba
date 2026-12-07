from django.apps import AppConfig


class CanalSmsConfig(AppConfig):
    name = "djangom.canal_sms"
    label = "djangom_canal_sms"
    verbose_name = "Canal SMS"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from djangom import permisos
        from djangom.bandeja import canales

        from .canal import CanalSms

        canales.registrar(CanalSms)
        permisos.heredar_alcance(self.get_model("BajaSms"), "bandeja")
