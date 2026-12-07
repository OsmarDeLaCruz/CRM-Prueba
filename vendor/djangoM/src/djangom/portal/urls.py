"""Lo que ve el cliente: `path("portal/", include("djangom.portal.urls"))` en el urls.py del proyecto."""

from django.urls import path

from . import vistas

app_name = "djangom_portal"

urlpatterns = [
    path("", vistas.inicio, name="inicio"),
    path("entrar/", vistas.entrar, name="entrar"),
    path("salir/", vistas.salir, name="salir"),
    path("recuperar/", vistas.recuperar, name="recuperar"),
    path("enlace/<str:token>/", vistas.enlace, name="enlace"),
    path("documentos/", vistas.documentos, name="documentos"),
    path("documentos/subir/", vistas.subir, name="subir"),
    path("solicitudes/", vistas.solicitudes, name="solicitudes"),
    path("archivos/<int:pk>/", vistas.descargar, name="descargar"),
    path("ver/<str:clave>/", vistas.recurso, name="recurso"),
    path("ver/<str:clave>/<str:pk>/", vistas.detalle, name="detalle"),
]
