"""Rutas de las pruebas de djangom.produccion y de sus capturas (`/marco/?url=...&anchos=320,390`)."""

from django.urls import include, path

from tests.embudo_urls import entrar, marco

urlpatterns = [
    path("produccion/", include("djangom.produccion.urls")),
    path("ventas/", include("djangom.ventas.urls")),
    path("contactos/", include("djangom.contactos.urls")),
    path("entrar/", entrar, name="login"),
    path("entrar/<int:pk>/", entrar),
    path("marco/", marco),
]
