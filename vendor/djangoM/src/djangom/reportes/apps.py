from django.apps import AppConfig

from .nucleo import MODULO


class ReportesConfig(AppConfig):
    name = "djangom.reportes"
    label = "djangom_reportes"
    verbose_name = "Reportes"

    def ready(self):
        from django.utils.module_loading import autodiscover_modules

        from djangom import permisos
        from djangom.conf import ajuste

        permisos.registrar_modulo(MODULO, ajuste("REPORTES_NOMBRE", "Reportes"), url="djangom_reportes:catalogo")
        autodiscover_modules("reportes")
