"""Portal de clientes: /portal/ (namespace «portal», incluido desde nucleo/urls.py)."""

from django.urls import path

from . import vistas_portal

app_name = "portal"

urlpatterns = [
    path("", vistas_portal.inicio, name="inicio"),
    path("solicitar/", vistas_portal.solicitar, name="solicitar"),
]
