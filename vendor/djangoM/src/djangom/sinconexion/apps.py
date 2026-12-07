from django.apps import AppConfig


class SinConexionConfig(AppConfig):
    """App para el modelo Envio, las plantillas, los estáticos y el templatetag de la PWA sin conexión."""

    name = "djangom.sinconexion"
    label = "djangom_sinconexion"
    verbose_name = "Sin conexión"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from . import checks  # noqa: F401 - registra el system check de importScripts
