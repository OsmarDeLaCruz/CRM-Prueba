"""Rutas de equipos entregados (actas de nacimiento)."""

from django.urls import path

from . import vistas_equipos as v

urlpatterns = [
    path("equipos/", v.equipos, name="equipos"),
    path("equipos/nuevo/", v.equipo_nuevo, name="equipo_nuevo"),
    path("equipos/serie/", v.equipo_serie, name="equipo_serie"),
    path("equipos/<int:pk>/", v.equipo_detalle, name="equipo_detalle"),
    path("equipos/<int:pk>/estado/", v.equipo_estado, name="equipo_estado"),
    path("equipos/<int:pk>/revision/", v.equipo_revision, name="equipo_revision"),
    path("equipos/<int:pk>/firma/<str:lado>/", v.equipo_firma, name="equipo_firma"),
    path("equipos/<int:pk>/firma/<str:lado>/quitar/", v.equipo_firma_borrar, name="equipo_firma_borrar"),
    path("equipos/<int:pk>/servicios/", v.equipo_servicio, name="equipo_servicio"),
    path("equipos/<int:pk>/servicios/<int:servicio_pk>/quitar/", v.equipo_servicio_quitar,
         name="equipo_servicio_quitar"),
    path("equipos/<int:pk>/archivos/", v.equipo_archivo, name="equipo_archivo"),
    path("equipos/<int:pk>/archivos/<int:adjunto_pk>/", v.equipo_archivo_ver, name="equipo_archivo_ver"),
    path("equipos/<int:pk>/archivos/<int:adjunto_pk>/quitar/", v.equipo_archivo_quitar, name="equipo_archivo_quitar"),
    path("equipos/<int:pk>/pdf/", v.equipo_pdf, name="equipo_pdf"),
]
