from django.apps import AppConfig


class ImportarConfig(AppConfig):
    """App solo para que Django encuentre la plantilla y el CSS de la vista de importar."""

    name = "djangom.importar"
    label = "djangom_importar"
    verbose_name = "Importar"
