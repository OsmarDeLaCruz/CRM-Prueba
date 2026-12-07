from django.apps import AppConfig


class AgenteConfig(AppConfig):
    name = "djangom.agente"
    label = "djangom_agente"
    verbose_name = "Agente de IA"
    default_auto_field = "django.db.models.BigAutoField"
    djangom_requiere = {"ANTHROPIC_API_KEY": "la llave de Anthropic del cliente; sin ella, el agente no responde."}
