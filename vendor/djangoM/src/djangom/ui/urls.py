"""URLs de djangom.ui: `path("ui/", include("djangom.ui.urls"))` en el urls.py del proyecto. Solo hace falta si el
menú lleva el botón de fijarlo (`{% include "djangom/ui/_riel.html" with fijar=… %}`)."""

from django.urls import path

from . import vistas

app_name = "djangom_ui"

urlpatterns = [path("riel/fijar/", vistas.fijar_riel, name="fijar_riel")]
