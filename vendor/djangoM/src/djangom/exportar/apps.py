from django.apps import AppConfig


class ExportarConfig(AppConfig):
    """App para que Django encuentre la plantilla del PDF (`djangom/exportar/tabla_pdf.html`) y su CSS."""

    name = "djangom.exportar"
    label = "djangom_exportar"
    verbose_name = "Exportar"
