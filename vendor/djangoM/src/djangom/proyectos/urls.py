"""URLs de proyectos: `path("proyectos/", include("djangom.proyectos.urls"))` en el urls.py del proyecto."""

from django.urls import path

from . import vistas

app_name = "djangom_proyectos"

urlpatterns = [
    path("", vistas.lista, name="lista"),
    path("nuevo/", vistas.nuevo, name="nuevo"),
    path("horas/", vistas.horas, name="horas"),
    path("horas/nuevas/", vistas.horas_nuevas, name="horas_nuevas"),
    path("horas/exportar/", vistas.horas_exportar, name="horas_exportar"),
    path("horas/<int:pk>/corregir/", vistas.horas_corregir, name="horas_corregir"),
    path("horas/<int:pk>/anular/", vistas.horas_anular, name="horas_anular"),
    path("paquetes/<int:pk>/editar/", vistas.paquete_editar, name="paquete_editar"),
    path("paquetes/<int:pk>/cancelar/", vistas.paquete_cancelar, name="paquete_cancelar"),
    path("<int:pk>/", vistas.detalle, name="detalle"),
    path("<int:pk>/editar/", vistas.editar, name="editar"),
    path("<int:pk>/estado/", vistas.cambiar_estado, name="estado"),
    path("<int:pk>/paquetes/nuevo/", vistas.paquete_nuevo, name="paquete_nuevo"),
]
