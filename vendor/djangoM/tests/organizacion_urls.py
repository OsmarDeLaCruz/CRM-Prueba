"""Rutas de las pruebas de djangom.organizacion: sus pantallas y las de los documentos que acota."""

from django.http import HttpResponse
from django.urls import include, path

urlpatterns = [
    path("organizaciones/", include("djangom.organizacion.urls")),
    path("compras/", include("djangom.compras.urls")),
    path("pagos/", include("djangom.pagos.urls")),
    path("ventas/", include("djangom.ventas.urls")),
    path("catalogo/", include("djangom.catalogo.urls")),
    path("contactos/", include("djangom.contactos.urls")),
    path("adjuntos/", include("djangom.adjuntos.urls")),
    path("actividades/", include("djangom.actividades.urls")),
    path("entrar/", lambda request: HttpResponse("login"), name="login"),
]
