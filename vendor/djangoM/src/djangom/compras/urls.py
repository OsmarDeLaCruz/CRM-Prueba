"""URLs de compras: `path("compras/", include("djangom.compras.urls"))` en el urls.py del proyecto."""

from django.urls import path

from . import vistas, vistas_captura, vistas_facturas

app_name = "djangom_compras"

urlpatterns = [
    path("", vistas.listado, name="listado"),
    path("exportar/", vistas.exportar, name="exportar"),
    path("nueva/", vistas_captura.nueva, name="nueva"),
    path("calcular/", vistas_captura.calcular, name="calcular"),
    path("productos/", vistas.buscar_producto, name="buscar_producto"),
    path("<int:pk>/", vistas.detalle, name="detalle"),
    path("<int:pk>/editar/", vistas_captura.editar, name="editar"),
    path("<int:pk>/enviar/", vistas.enviar, name="enviar"),
    path("<int:pk>/reabrir/", vistas.reabrir, name="reabrir"),
    path("<int:pk>/cancelar/", vistas.cancelar, name="cancelar"),
    path("<int:pk>/correo/", vistas.correo, name="correo"),
    path("<int:pk>/pdf/", vistas.pdf, name="pdf"),
    path("<int:pk>/recibir/", vistas_captura.recibir, name="recibir"),
    path("recepciones/<int:pk>/revertir/", vistas_captura.revertir_recepcion, name="revertir_recepcion"),
    path("facturas/", vistas_facturas.listado, name="facturas"),
    path("facturas/exportar/", vistas_facturas.exportar, name="exportar_facturas"),
    path("facturas/nueva/", vistas_facturas.nueva, name="factura_nueva"),
    path("facturas/<int:pk>/", vistas_facturas.detalle, name="factura"),
    path("facturas/<int:pk>/pagar/", vistas_facturas.pagar, name="pagar"),
    path("facturas/<int:pk>/cancelar/", vistas_facturas.cancelar, name="cancelar_factura"),
]
