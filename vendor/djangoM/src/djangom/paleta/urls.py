"""`path("paleta/", include("djangom.paleta.urls"))` en el urls.py del proyecto; `{% paleta %}` encuentra la búsqueda
por el nombre `djangom_paleta:buscar`."""

from django.urls import path

from .vistas import buscar

app_name = "djangom_paleta"
urlpatterns = [path("buscar/", buscar, name="buscar")]
