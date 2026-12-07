from django.apps import AppConfig


class HojaConfig(AppConfig):
    """Sin modelos: la app existe por su plantilla y sus estáticos."""

    name = "djangom.hoja"
    label = "djangom_hoja"
    verbose_name = "Hoja"
