from django.apps import AppConfig


class PaletaConfig(AppConfig):
    """App para que Django encuentre las plantillas, los estáticos y el templatetag de la paleta de comandos."""

    name = "djangom.paleta"
    label = "djangom_paleta"
    verbose_name = "Paleta de comandos"
