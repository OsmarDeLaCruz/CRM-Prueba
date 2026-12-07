"""URLs de gastos: `path("gastos/", include("djangom.gastos.urls"))` en el urls.py del proyecto."""

from django.urls import path

from . import vistas

app_name = "djangom_gastos"

urlpatterns = [
    path("", vistas.lista, name="lista"),
    path("nuevo/", vistas.nuevo, name="nuevo"),
    path("exportar/", vistas.exportar, name="exportar"),
    path("reporte/", vistas.reporte, name="reporte"),
    path("reporte/exportar/", vistas.reporte_exportar, name="reporte_exportar"),
    path("categorias/", vistas.categorias, name="categorias"),
    path("categorias/nueva/", vistas.categoria_nueva, name="categoria_nueva"),
    path("categorias/<int:pk>/", vistas.categoria_editar, name="categoria_editar"),
    path("<int:pk>/", vistas.detalle, name="detalle"),
    path("<int:pk>/editar/", vistas.editar, name="editar"),
    path("<int:pk>/enviar/", vistas.enviar, name="enviar"),
    path("<int:pk>/aprobar/", vistas.aprobar, name="aprobar"),
    path("<int:pk>/rechazar/", vistas.rechazar, name="rechazar"),
    path("<int:pk>/corregir/", vistas.corregir, name="corregir"),
    path("<int:pk>/reembolsar/", vistas.reembolsar, name="reembolsar"),
    path("<int:pk>/revertir-reembolso/", vistas.revertir_reembolso, name="revertir_reembolso"),
    path("<int:pk>/cancelar/", vistas.cancelar, name="cancelar"),
    path("<int:pk>/comprobantes/", vistas.comprobante_subir, name="comprobante_subir"),
    path("<int:pk>/comprobantes/<int:adjunto>/", vistas.comprobante, name="comprobante"),
    path("<int:pk>/comprobantes/<int:adjunto>/quitar/", vistas.comprobante_quitar, name="comprobante_quitar"),
]
