"""Rutas de levantamientos y del lado interno del portal (namespace «comercial»)."""

from django.urls import path

from . import vistas_levantamientos as lev
from . import vistas_portal as portal

urlpatterns = [
    path("levantamientos/", lev.listado, name="levantamientos"),
    path("levantamientos/nuevo/", lev.nuevo, name="levantamiento_nuevo"),
    path("levantamientos/<int:pk>/", lev.detalle, name="levantamiento_detalle"),
    path("levantamientos/<int:pk>/estado/", lev.estado, name="levantamiento_estado"),
    path("levantamientos/<int:pk>/enlace/", lev.enlace, name="levantamiento_enlace"),
    path("levantamientos/<int:pk>/archivos/", lev.archivos_subir, name="levantamiento_archivos"),
    path("levantamientos/<int:pk>/archivos/<int:apk>/", lev.archivo, name="levantamiento_archivo"),
    path("levantamientos/<int:pk>/archivos/<int:apk>/quitar/", lev.archivo_archivar, name="levantamiento_archivo_quitar"),
    path("solicitudes-portal/", portal.solicitudes, name="solicitudes_portal"),
    path("solicitudes-portal/accion/", portal.solicitudes_accion, name="solicitudes_portal_accion"),
    path("solicitudes-portal/<int:pk>/visita/", portal.visita_atender, name="solicitud_portal_visita"),
    path("clientes/<int:cliente_pk>/portal/", portal.portal_cliente, name="portal_cliente"),
]
