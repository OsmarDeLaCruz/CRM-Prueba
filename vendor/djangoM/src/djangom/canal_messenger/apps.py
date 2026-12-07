from django.apps import AppConfig

OBJETO = "page"


class CanalMessengerConfig(AppConfig):
    name = "djangom.canal_messenger"
    label = "djangom_canal_messenger"
    verbose_name = "Messenger"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from djangom.bandeja import canales
        from djangom.meta import enrutador, mantenimiento

        from . import plantillas, ruteo
        from .canal import CanalMessenger

        canales.registrar(CanalMessenger)
        enrutador.registrar_objeto(OBJETO, ruteo.manejar)
        mantenimiento.registrar_barrido("messenger_plantillas", plantillas.barrer)
