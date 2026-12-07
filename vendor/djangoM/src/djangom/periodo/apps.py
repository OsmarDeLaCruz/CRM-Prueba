from django.apps import AppConfig


class PeriodoConfig(AppConfig):
    """App solo para que Django encuentre las plantillas de la barra y del filtro de periodo."""

    name = "djangom.periodo"
    label = "djangom_periodo"
    verbose_name = "Periodo"
