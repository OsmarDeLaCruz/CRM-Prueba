"""URLs de firmas: `path("firmas/", include("djangom.firmas.urls"))` en el urls.py del proyecto.

La verificación queda en /firmas/verificar/<token>/, que es la URL del QR del PDF: no se cambia de prefijo una vez
impresos documentos con ella."""

from django.urls import path

from . import vistas

app_name = "djangom_firmas"

urlpatterns = [
    path("de/<int:ct>/<str:oid>/", vistas.firmar, name="firmar"),
    path("verificar/<str:token>/", vistas.verificar, name="verificar"),
]
