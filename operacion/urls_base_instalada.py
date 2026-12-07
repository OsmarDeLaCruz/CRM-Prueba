"""Rutas de la base instalada del cliente (alta y edición; la lista está en la ficha del cliente)."""

from django.urls import path

from . import vistas_base_instalada as v

urlpatterns = [
    path("base-instalada/cliente/<int:cliente_pk>/nuevo/", v.nuevo, name="instalado_nuevo"),
    path("base-instalada/<int:pk>/editar/", v.editar, name="instalado_editar"),
]
