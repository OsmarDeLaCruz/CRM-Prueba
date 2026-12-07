from django.apps import AppConfig


class NucleoConfig(AppConfig):
    name = "nucleo"
    verbose_name = "Núcleo"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from . import fotos, paleta, roles

        fotos.registrar()
        roles.registrar()
        paleta.registrar()
