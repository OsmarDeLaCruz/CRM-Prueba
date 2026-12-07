"""Rutas de las pantallas de compras (namespace «compras»)."""

from django.urls import path

from . import vistas_autorizadores as aut
from . import vistas_facturas as fac
from . import vistas_orden_captura as captura
from . import vistas_ordenes as ordenes
from . import vistas_solicitudes as sol

urlpatterns = [
    path("solicitudes/", sol.solicitudes, name="solicitudes"),
    path("solicitudes/nueva/", sol.solicitud_nueva, name="solicitud_nueva"),
    path("solicitudes/minimos/", sol.solicitar_minimos, name="solicitar_minimos"),
    path("solicitudes/generar-orden/", sol.generar_oc, name="generar_oc"),
    path("solicitudes/<int:pk>/", sol.solicitud_detalle, name="solicitud_detalle"),
    path("solicitudes/<int:pk>/estado/", sol.solicitud_estado, name="solicitud_estado"),
    path("solicitudes/<int:pk>/urgencia/", sol.solicitud_urgente, name="solicitud_urgente"),
    path("ordenes/", ordenes.ordenes, name="ordenes"),
    path("ordenes/exportar/", ordenes.exportar, name="ordenes_exportar"),
    path("ordenes/nueva/", captura.nueva, name="orden_nueva"),
    path("ordenes/calcular/", captura.calcular, name="orden_calcular"),
    path("ordenes/productos/", captura.buscar_producto, name="orden_productos"),
    path("ordenes/<int:pk>/", ordenes.detalle, name="orden_detalle"),
    path("ordenes/<int:pk>/editar/", captura.editar, name="orden_editar"),
    path("ordenes/<int:pk>/autorizar/", ordenes.autorizar, name="orden_autorizar"),
    path("ordenes/<int:pk>/enviar/", ordenes.enviar, name="orden_enviar"),
    path("ordenes/<int:pk>/cancelar/", ordenes.cancelar, name="orden_cancelar"),
    path("ordenes/<int:pk>/recibir/", captura.recibir, name="orden_recibir"),
    path("ordenes/<int:pk>/pdf/", ordenes.pdf, name="orden_pdf"),
    path("facturas/", fac.facturas, name="facturas"),
    path("facturas/nueva/", fac.nueva, name="factura_nueva"),
    path("facturas/historial/", fac.historial, name="historial_proveedor"),
    path("facturas/<int:pk>/", fac.detalle, name="factura"),
    path("facturas/<int:pk>/pagar/", fac.pagar, name="factura_pagar"),
    path("facturas/<int:pk>/cancelar/", fac.cancelar, name="factura_cancelar"),
    path("autorizadores/", aut.autorizadores, name="autorizadores"),
    path("autorizadores/nuevo/", aut.autorizador_form, name="autorizador_nuevo"),
    path("autorizadores/<int:pk>/", aut.autorizador_form, name="autorizador_editar"),
]
