"""Rutas de las pruebas de djangom.mcp: como las montaría un CRM."""

from django.urls import include, path

urlpatterns = [
    path("", include("djangom.mcp.urls")),
    path("o/", include("djangom.mcp.urls_oauth")),
    path("agentes/", include("djangom.mcp.urls_crm")),
    path("agentes/", include("djangom.acciones.urls_crm")),
]
