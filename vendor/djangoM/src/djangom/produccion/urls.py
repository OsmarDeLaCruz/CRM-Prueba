"""URLs de producción: `path("produccion/", include("djangom.produccion.urls"))` en el urls.py del proyecto."""

from django.urls import include, path

from . import vistas
from .tablero import TableroProduccion

app_name = "djangom_produccion"

urlpatterns = [
    path("", vistas.lista, name="lista"),
    path("exportar/", vistas.exportar, name="exportar"),
    path("nueva/", vistas.nueva, name="nueva"),
    path("tablero/", include(TableroProduccion.rutas("tablero"))),
    path("retrasos/", vistas.retrasos, name="retrasos"),
    path("retrasos/exportar/", vistas.retrasos_exportar, name="retrasos_exportar"),
    path("variacion/", vistas.variacion, name="variacion"),
    path("variacion/exportar/", vistas.variacion_exportar, name="variacion_exportar"),
    path("etapas/", vistas.etapas, name="etapas"),
    path("listas/", vistas.listas, name="listas"),
    path("listas/nueva/", vistas.lista_nueva, name="lista_nueva"),
    path("listas/<int:pk>/", vistas.lista_materiales, name="lista_materiales"),
    path("listas/<int:pk>/editar/", vistas.lista_editar, name="lista_editar"),
    path("listas/<int:pk>/version/", vistas.lista_version, name="lista_version"),
    path("listas/<int:pk>/publicar/", vistas.lista_publicar, name="lista_publicar"),
    path("listas/<int:pk>/retirar/", vistas.lista_retirar, name="lista_retirar"),
    path("<int:pk>/", vistas.detalle, name="detalle"),
    path("<int:pk>/editar/", vistas.editar, name="editar"),
    path("<int:pk>/liberar/", vistas.liberar, name="liberar"),
    path("<int:pk>/reservar/", vistas.reservar, name="reservar"),
    path("<int:pk>/soltar/", vistas.soltar_reservas, name="soltar"),
    path("<int:pk>/consumir/", vistas.consumir, name="consumir"),
    path("<int:pk>/avance/", vistas.avance, name="avance"),
    path("<int:pk>/terminar/", vistas.terminar, name="terminar"),
    path("<int:pk>/cancelar/", vistas.cancelar, name="cancelar"),
    path("<int:pk>/revertir-consumo/", vistas.revertir_consumo, name="revertir_consumo"),
    path("<int:pk>/revertir-avance/", vistas.revertir_avance, name="revertir_avance"),
]
