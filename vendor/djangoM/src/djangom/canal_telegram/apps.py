from django.apps import AppConfig


class CanalTelegramConfig(AppConfig):
    name = "djangom.canal_telegram"
    label = "djangom_canal_telegram"
    verbose_name = "Canal de Telegram"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from djangom import permisos
        from djangom.bandeja import canales

        from .canal import CanalTelegram

        canales.registrar(CanalTelegram)
        permisos.heredar_alcance(self.get_model("EstadoDeChat"), "bandeja")
