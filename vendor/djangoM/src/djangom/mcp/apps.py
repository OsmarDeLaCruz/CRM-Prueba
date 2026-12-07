from django.apps import AppConfig


class McpConfig(AppConfig):
    name = "djangom.mcp"
    label = "djangom_mcp"
    verbose_name = "Conector MCP"
    default_auto_field = "django.db.models.BigAutoField"
    djangom_requiere = {
        "MCP_RECURSO": "URL pública del MCP; sin ella, Origin y audiencia salen del Host (DNS rebinding).",
    }
