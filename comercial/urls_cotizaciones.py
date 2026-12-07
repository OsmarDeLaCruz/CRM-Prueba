"""Rutas de cotizaciones (namespace «comercial», incluidas desde comercial/urls.py)."""

from django.urls import path

from . import vistas_cotizaciones as v
from . import vistas_cotizaciones_acciones as a
from . import vistas_cotizaciones_editor as ed
from . import vistas_duplicadas as dup

urlpatterns = [
    path("cotizaciones/", v.listado, name="cotizaciones"),
    path("cotizaciones/exportar/", v.exportar, name="cotizaciones_exportar"),
    path("cotizaciones/duplicadas/", dup.listado, name="alertas_duplicadas"),
    path("cotizaciones/duplicadas/<int:pk>/", dup.resolver, name="alerta_duplicada_resolver"),
    path("cotizaciones/nueva/", ed.nueva, name="cotizacion_nueva"),
    path("cotizaciones/calcular/", ed.calcular, name="cotizacion_calcular"),
    path("cotizaciones/<int:pk>/borrador/eliminar/", ed.borrador_eliminar, name="cotizacion_borrador_eliminar"),
    path("cotizaciones/productos/", ed.productos, name="cotizacion_productos"),
    path("cotizaciones/productos/<int:pk>/acoplamiento/", ed.producto_para_acoplamiento,
         name="cotizacion_producto_acoplamiento"),
    path("cotizaciones/<int:pk>/", v.detalle, name="cotizacion_detalle"),
    path("cotizaciones/<int:pk>/pdf/", v.pdf, name="cotizacion_pdf"),
    path("cotizaciones/<int:pk>/editar/", ed.editar, name="cotizacion_editar"),
    path("cotizaciones/<int:pk>/partidas/<int:partida>/acoplamiento/", ed.acoplamiento, name="cotizacion_acoplamiento"),
    path("cotizaciones/<int:pk>/estado/", a.estado, name="cotizacion_estado"),
    path("cotizaciones/<int:pk>/convertir/", a.convertir, name="cotizacion_convertir"),
    path("cotizaciones/<int:pk>/version/", a.nueva_version, name="cotizacion_version"),
    path("cotizaciones/<int:pk>/duplicar/", a.duplicar, name="cotizacion_duplicar"),
    path("cotizaciones/<int:pk>/levantamiento/", a.pedir_levantamiento, name="cotizacion_levantamiento"),
]
