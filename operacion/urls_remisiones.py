"""Rutas de remisiones."""

from django.urls import path

from . import vistas_remisiones as v
from . import vistas_remisiones_acciones as a

urlpatterns = [
    path("remisiones/", v.remisiones, name="remisiones"),
    path("remisiones/exportar/", v.remisiones_exportar, name="remisiones_exportar"),
    path("remisiones/nueva/", v.remision_nueva, name="remision_nueva"),
    path("remisiones/<int:pk>/", v.remision_detalle, name="remision_detalle"),
    path("remisiones/<int:pk>/corregir/", v.remision_editar, name="remision_editar"),
    path("remisiones/<int:pk>/pdf/", v.remision_pdf, name="remision_pdf"),
    path("remisiones/<int:pk>/salida/", a.remision_salida, name="remision_salida"),
    path("remisiones/<int:pk>/facturar/", a.remision_facturar, name="remision_facturar"),
    path("remisiones/<int:pk>/cancelar/", a.remision_cancelar, name="remision_cancelar"),
    path("remisiones/<int:pk>/devolver/", a.remision_devolver, name="remision_devolver"),
    path("remisiones/<int:pk>/recibido/", a.remision_recibido, name="remision_recibido"),
    path("remisiones/<int:pk>/firma/quitar/", a.remision_firma_borrar, name="remision_firma_borrar"),
]
