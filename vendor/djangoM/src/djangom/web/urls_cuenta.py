"""Rutas de la cuenta propia: `path("cuenta/", include("djangom.web.urls_cuenta"))` (ver djangom.web.vistas_cuenta)."""

from django.urls import path

from .vistas_cuenta import cambiar_contrasena, mi_cuenta

urlpatterns = [
    path("", mi_cuenta, name="mi_cuenta"),
    path("contrasena/", cambiar_contrasena, name="cambiar_contrasena"),
]
