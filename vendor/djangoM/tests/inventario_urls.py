"""Rutas de las pruebas de djangom.inventario (tests/test_inventario_vistas.py usa este ROOT_URLCONF)."""

from django.http import HttpResponse
from django.urls import include, path

urlpatterns = [
    path("inventario/", include("djangom.inventario.urls")),
    path("catalogo/", include("djangom.catalogo.urls")),
    path("entrar/", lambda request: HttpResponse("login"), name="login"),
]
