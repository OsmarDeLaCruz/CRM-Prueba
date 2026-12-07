"""Rutas del asistente, con sesión. En el urls.py del proyecto:

path("asistente/", include("djangom.asistente.urls")),
"""

from django.urls import path

from . import vistas

app_name = "djangom_asistente"

urlpatterns = [
    path("", vistas.inicio, name="inicio"),
    path("enviar/", vistas.enviar, name="enviar"),
    path("<int:pk>/", vistas.conversacion, name="conversacion"),
    path("<int:pk>/aprobar/<int:confirmacion>/", vistas.aprobar, name="aprobar"),
    path("<int:pk>/borrar/", vistas.borrar, name="borrar"),
]
