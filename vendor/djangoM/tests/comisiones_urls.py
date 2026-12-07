"""Rutas de las pruebas de djangom.comisiones y de sus capturas (`/marco/?url=...&anchos=320,390`)."""

from django.urls import include, path

from tests.embudo_urls import entrar, marco

urlpatterns = [
    path("comisiones/", include("djangom.comisiones.urls")),
    path("pagos/", include("djangom.pagos.urls")),
    path("ventas/", include("djangom.ventas.urls")),
    path("catalogo/", include("djangom.catalogo.urls")),
    path("contactos/", include("djangom.contactos.urls")),
    path("adjuntos/", include("djangom.adjuntos.urls")),
    path("actividades/", include("djangom.actividades.urls")),
    path("entrar/", entrar, name="login"),
    path("entrar/<int:pk>/", entrar),
    path("marco/", marco),
]
