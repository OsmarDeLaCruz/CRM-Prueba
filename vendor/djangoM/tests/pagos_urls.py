"""Rutas de las pruebas de djangom.pagos (tests/test_pagos*.py usan este ROOT_URLCONF)."""

from django.http import HttpResponse
from django.urls import include, path

urlpatterns = [
    path("pagos/", include("djangom.pagos.urls")),
    path("ventas/", include("djangom.ventas.urls")),
    path("catalogo/", include("djangom.catalogo.urls")),
    path("contactos/", include("djangom.contactos.urls")),
    path("entrar/", lambda request: HttpResponse("login"), name="login"),
]
