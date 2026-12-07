from django.apps import AppConfig


class GraficasConfig(AppConfig):
    """App solo por el estático: `djangom/graficas/graficas.css` con los lienzos de `adaptable()`."""

    name = "djangom.graficas"
    label = "djangom_graficas"
    verbose_name = "Gráficas"
