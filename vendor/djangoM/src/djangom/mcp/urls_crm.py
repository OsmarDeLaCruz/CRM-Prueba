"""Pantalla de conexiones de agentes, con sesión: `path("agentes/", include("djangom.mcp.urls_crm"))`."""

from django.urls import path

from . import vistas_crm

app_name = "djangom_mcp_crm"

urlpatterns = [
    path("conexiones/", vistas_crm.conexiones, name="conexiones"),
    path("conexiones/<int:pk>/revocar/", vistas_crm.revocar, name="revocar"),
]
