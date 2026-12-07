"""Rutas de las pruebas de djangom.compras (tests/test_compras*.py usan este ROOT_URLCONF)."""

from django.http import HttpResponse
from django.urls import include, path

urlpatterns = [
    path("compras/", include("djangom.compras.urls")),
    path("pagos/", include("djangom.pagos.urls")),
    path("ventas/", include("djangom.ventas.urls")),
    path("catalogo/", include("djangom.catalogo.urls")),
    path("contactos/", include("djangom.contactos.urls")),
    path("adjuntos/", include("djangom.adjuntos.urls")),
    path("entrar/", lambda request: HttpResponse("login"), name="login"),
]
