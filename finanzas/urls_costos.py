from django.urls import path

from . import vistas_costos as v

urlpatterns = [
    path("costos/", v.costos, name="costos"),
    path("costos/<int:pk>/", v.costo_detalle, name="costo_detalle"),
    path("costos/<int:pk>/confirmar/", v.confirmar, name="costo_confirmar"),
    path("costos/<int:pk>/corregir/", v.corregir, name="costo_corregir"),
    path("costos/<int:pk>/cobro/", v.cobro, name="costo_cobro"),
]
