"""URLs de contactos: `path("contactos/", include("djangom.contactos.urls"))` en el urls.py del proyecto."""

from django.urls import path

from . import vistas
from .importaciones import VistaImportarContactos

app_name = "djangom_contactos"

urlpatterns = [
    path("", vistas.listado, name="listado"),
    path("buscar/", vistas.buscar_json, name="buscar"),
    path("exportar/", vistas.exportar, name="exportar"),
    path("importar/", VistaImportarContactos.as_view(), name="importar"),
    path("nuevo/", vistas.nuevo, name="nuevo"),
    path("<int:pk>/", vistas.detalle, name="detalle"),
    path("<int:pk>/editar/", vistas.editar, name="editar"),
    path("<int:pk>/archivar/", vistas.archivar, name="archivar"),
    path("<int:pk>/reactivar/", vistas.reactivar, name="reactivar"),
    path("<int:pk>/fusionar/", vistas.fusionar, name="fusionar"),
    path("<int:pk>/direcciones/nueva/", vistas.direccion_nueva, name="direccion_nueva"),
    path("direcciones/<int:pk>/", vistas.direccion_editar, name="direccion_editar"),
    path("direcciones/<int:pk>/quitar/", vistas.direccion_quitar, name="direccion_quitar"),
    path("<int:pk>/personas/nueva/", vistas.persona_nueva, name="persona_nueva"),
    path("personas/<int:pk>/", vistas.persona_editar, name="persona_editar"),
    path("personas/<int:pk>/quitar/", vistas.persona_quitar, name="persona_quitar"),
]
