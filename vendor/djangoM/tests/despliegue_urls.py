"""Rutas para las pruebas de verificar_produccion: la salud de djangom.web y ningún admin."""

from django.urls import include, path

urlpatterns = [path("", include("djangom.web.urls"))]
