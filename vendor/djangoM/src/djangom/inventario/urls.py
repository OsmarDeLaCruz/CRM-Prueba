"""URLs del inventario: `path("inventario/", include("djangom.inventario.urls"))` en el urls.py del proyecto."""

from django.urls import path

from . import vistas, vistas_conteo

app_name = "djangom_inventario"

urlpatterns = [
    path("", vistas.existencias, name="existencias"),
    path("producto/<int:pk>/", vistas.kardex, name="kardex"),
    path("movimientos/nuevo/<str:tipo>/", vistas.movimiento_nuevo, name="movimiento_nuevo"),
    path("movimientos/<int:pk>/", vistas.movimiento, name="movimiento"),
    path("movimientos/<int:pk>/revertir/", vistas.movimiento_revertir, name="movimiento_revertir"),
    path("almacenes/", vistas.almacenes, name="almacenes"),
    path("almacenes/<int:pk>/", vistas.almacen_editar, name="almacen_editar"),
    path("importar/", vistas.ImportarExistenciasVista.as_view(), name="importar"),
    path("conteos/", vistas_conteo.conteos, name="conteos"),
    path("conteos/<int:pk>/", vistas_conteo.conteo, name="conteo"),
    path("conteos/<int:pk>/aplicar/", vistas_conteo.conteo_aplicar, name="conteo_aplicar"),
    path("conteos/<int:pk>/cancelar/", vistas_conteo.conteo_cancelar, name="conteo_cancelar"),
]
