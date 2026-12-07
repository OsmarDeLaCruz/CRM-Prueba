"""URLs de comisiones: `path("comisiones/", include("djangom.comisiones.urls"))` en el urls.py del proyecto."""

from django.urls import path

from . import vistas

app_name = "djangom_comisiones"

urlpatterns = [
    path("", vistas.lista, name="lista"),
    path("exportar/", vistas.exportar, name="exportar"),
    path("marcar-pagadas/", vistas.marcar_pagadas, name="marcar_pagadas"),
    path("ajustes/nuevo/", vistas.ajuste_nuevo, name="ajuste_nuevo"),
    path("periodos/", vistas.periodos, name="periodos"),
    path("periodos/calcular/", vistas.calcular, name="calcular"),
    path("periodos/cerrar/", vistas.cerrar, name="cerrar"),
    path("periodos/reabrir/", vistas.reabrir, name="reabrir"),
    path("reglas/", vistas.reglas, name="reglas"),
    path("reglas/nueva/", vistas.regla_nueva, name="regla_nueva"),
    path("reglas/<int:pk>/", vistas.regla_editar, name="regla_editar"),
    path("reglas/<int:pk>/eliminar/", vistas.regla_eliminar, name="regla_eliminar"),
    path("<int:pk>/", vistas.detalle, name="detalle"),
    path("<int:pk>/revertir/", vistas.ajuste_revertir, name="ajuste_revertir"),
    path("<int:pk>/revertir-pago/", vistas.revertir_pago, name="revertir_pago"),
    path("<int:pk>/desmarcar/", vistas.desmarcar, name="desmarcar"),
]
