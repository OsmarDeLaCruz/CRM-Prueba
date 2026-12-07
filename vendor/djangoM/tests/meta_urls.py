"""Rutas de las pruebas de djangom.meta y djangom.canal_whatsapp."""

from django.urls import include, path

urlpatterns = [
    path("meta/", include("djangom.meta.urls")),
    path("bandeja/", include("djangom.bandeja.urls")),
    path("contactos/", include("djangom.contactos.urls")),
    path("adjuntos/", include("djangom.adjuntos.urls")),
]
