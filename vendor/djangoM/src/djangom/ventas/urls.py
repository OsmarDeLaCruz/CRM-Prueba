"""URLs de ventas: `path("ventas/", include("djangom.ventas.urls"))` en el urls.py del proyecto."""

from django.urls import path

from . import vistas, vistas_captura

app_name = "djangom_ventas"

urlpatterns = [
    path("", vistas.listado, name="listado"),
    path("exportar/", vistas.exportar, name="exportar"),
    path("nueva/", vistas_captura.nueva, name="nueva"),
    path("calcular/", vistas_captura.calcular, name="calcular"),
    path("<int:pk>/", vistas.detalle, name="detalle"),
    path("<int:pk>/editar/", vistas_captura.editar, name="editar"),
    path("<int:pk>/enviar/", vistas.enviar, name="enviar"),
    path("<int:pk>/reabrir/", vistas.reabrir, name="reabrir"),
    path("<int:pk>/aceptar/", vistas.aceptar, name="aceptar"),
    path("<int:pk>/cancelar/", vistas.cancelar, name="cancelar"),
    path("<int:pk>/duplicar/", vistas.duplicar, name="duplicar"),
    path("<int:pk>/nueva-version/", vistas.nueva_version, name="nueva_version"),
    path("<int:pk>/correo/", vistas.correo, name="correo"),
    path("<int:pk>/pdf/", vistas.pdf, name="pdf"),
    path("<int:pk>/entrega/", vistas_captura.entrega, name="entrega"),
    path("entregas/<int:pk>/revertir/", vistas_captura.revertir_entrega, name="revertir_entrega"),
]
