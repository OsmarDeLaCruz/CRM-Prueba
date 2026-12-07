"""URLs de pagos: `path("pagos/", include("djangom.pagos.urls"))` en el urls.py del proyecto."""

from django.urls import path

from . import vistas, vistas_cobro

app_name = "djangom_pagos"

urlpatterns = [
    path("", vistas.bandeja, name="bandeja"),
    path("exportar/", vistas.exportar_bandeja, name="exportar"),
    path("cobrar/", vistas_cobro.cobrar, name="cobrar"),
    path("cobrar/previa/", vistas_cobro.previa, name="previa"),
    path("recibos/<uuid:grupo>/", vistas_cobro.recibo, name="recibo"),
    path("recibos/<uuid:grupo>/pdf/", vistas_cobro.recibo_pdf, name="recibo_pdf"),
    path("recibos/<uuid:grupo>/revertir/", vistas_cobro.revertir_recibo, name="revertir_recibo"),
    path("filas/<int:pk>/revertir/", vistas_cobro.revertir_fila, name="revertir_fila"),
    path("anticipos/<int:pk>/aplicar/", vistas_cobro.aplicar, name="aplicar"),
    path("antiguedad/", vistas.antiguedad, name="antiguedad"),
    path("antiguedad/exportar/", vistas.exportar_antiguedad, name="exportar_antiguedad"),
    path("cuenta/<int:pk>/", vistas.cuenta, name="cuenta"),
    path("cuenta/<int:pk>/pdf/", vistas.cuenta_pdf, name="cuenta_pdf"),
    path("cuenta/<int:pk>/excel/", vistas.cuenta_excel, name="cuenta_excel"),
    path("cuenta/<int:pk>/devolver/", vistas_cobro.devolver, name="devolver"),
    path("caja/", vistas_cobro.caja, name="caja"),
    path("caja/exportar/", vistas_cobro.caja_excel, name="caja_excel"),
    path("proveedores/", vistas_cobro.proveedores, name="proveedores"),
    path("proveedores/nuevo/", vistas_cobro.proveedor_nuevo, name="proveedor_nuevo"),
]
