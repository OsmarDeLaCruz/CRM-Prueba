"""Rutas de salud, para incluir en la raíz del proyecto: `path("", include("djangom.web.urls"))`.

Con HTTPS en producción, solo /salud/ va exenta de la redirección: SECURE_REDIRECT_EXEMPT = [r"^salud/$"].
"""

from django.urls import path

from .vistas import salud, salud_base

urlpatterns = [
    path("salud/", salud, name="salud"),
    path("salud/base/", salud_base, name="salud_base"),
]
