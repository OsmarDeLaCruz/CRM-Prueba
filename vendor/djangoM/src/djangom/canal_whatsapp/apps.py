from django.apps import AppConfig

OBJETO = "whatsapp_business_account"


class CanalWhatsappConfig(AppConfig):
    name = "djangom.canal_whatsapp"
    label = "djangom_canal_whatsapp"
    verbose_name = "WhatsApp"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from djangom.bandeja import canales
        from djangom.meta import enrutador, mantenimiento

        from . import plantillas, ruteo
        from .canal import CanalWhatsapp

        canales.registrar(CanalWhatsapp)
        enrutador.registrar_objeto(OBJETO, ruteo.manejar)
        mantenimiento.registrar_barrido("whatsapp_plantillas", plantillas.barrer)
