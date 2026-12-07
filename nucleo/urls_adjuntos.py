"""Las rutas de djangom.adjuntos, con sus nombres, resguardadas por módulo dueño (nucleo.adjuntos). Reemplazan la include
de djangoM en vez de ir delante de ella: una ruta nueva de djangoM no queda abierta hasta que se declare aquí."""

from django.urls import path
from djangom.adjuntos import vistas

from .adjuntos import por_archivo, por_registro

app_name = "djangom_adjuntos"

urlpatterns = [
    path("de/<int:ct>/<str:oid>/", por_registro(vistas.objeto, "ver"), name="objeto"),
    path("de/<int:ct>/<str:oid>/subir/", por_registro(vistas.subir, "editar"), name="subir"),
    path("de/<int:ct>/<str:oid>/zip/", por_registro(vistas.descargar_zip, "ver"), name="zip"),
    path("<int:pk>/", por_archivo(vistas.descargar, "ver"), name="descargar"),
    path("<int:pk>/reemplazar/", por_archivo(vistas.reemplazar, "editar"), name="reemplazar"),
    path("<int:pk>/archivar/", por_archivo(vistas.archivar, "editar"), name="archivar"),
]
