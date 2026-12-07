"""Pantallas de tokens y confirmaciones, con sesión. En el urls.py del proyecto:

path("agentes/", include("djangom.acciones.urls_crm")),   # tokens/, confirmaciones/
"""

from django.urls import path

from . import vistas

app_name = "djangom_acciones_crm"

urlpatterns = [
    path("tokens/", vistas.tokens, name="tokens"),
    path("tokens/nuevo/", vistas.crear_token, name="crear_token"),
    path("tokens/<int:pk>/revocar/", vistas.revocar_token, name="revocar_token"),
    path("confirmaciones/", vistas.confirmaciones, name="confirmaciones"),
    path("confirmaciones/<int:pk>/decidir/", vistas.decidir, name="decidir"),
]
