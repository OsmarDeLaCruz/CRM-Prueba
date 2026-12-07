from django.apps import AppConfig


class DespliegueConfig(AppConfig):
    """Solo trae los comandos (verificar_produccion, respaldar_base, djangom_desplegar_plantillas, sembrar_demo,
    limpiar_demo); sin modelos."""

    name = "djangom.despliegue"
    label = "djangom_despliegue"
    verbose_name = "Despliegue"
