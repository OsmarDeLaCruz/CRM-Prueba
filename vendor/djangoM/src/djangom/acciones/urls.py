"""Rutas REST de djangom.acciones (ver `rest`). Se montan en el urls.py del proyecto:

    path("api/acciones/", include("djangom.acciones.urls")),   # GET catalogo/, POST <nombre>/

Las pantallas de tokens y confirmaciones van aparte, con sesión: `include("djangom.acciones.urls_crm")`.
"""

from django.urls import path

from . import rest

app_name = "djangom_acciones"

urlpatterns = [
    path("catalogo/", rest.catalogo, name="catalogo"),
    path("<str:nombre>/", rest.ejecutar, name="ejecutar"),
]
