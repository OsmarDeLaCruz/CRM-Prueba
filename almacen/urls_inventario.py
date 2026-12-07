"""Rutas de las pantallas de almacén: inventario, apartados, inventario físico, reporte, kardex, movimientos y
catálogos internos."""

from django.urls import path

from . import vistas_apartados as ap
from . import vistas_catalogos as cat
from . import vistas_conteo as co
from . import vistas_inventario as inv
from . import vistas_movimientos as mov
from . import vistas_no_inventariado as noinv
from . import vistas_reporte as rep

urlpatterns = [
    path("inventario/", inv.inventario_lista, name="inventario"),
    path("inventario/ajuste/", inv.ajuste, name="ajuste"),
    path("inventario/traspaso/", inv.traspaso, name="traspaso"),
    path("inventario/material/<int:pk>/surtir/", inv.material_surtir, name="material_surtir"),
    path("inventario/material/<int:pk>/solicitar-compra/", inv.material_solicitar_compra, name="material_compra"),
    path("inventario/apartados/", ap.apartados, name="apartados"),
    path("inventario/apartados/<int:pk>/avanzar/", ap.apartado_avanzar, name="apartado_avanzar"),
    path("inventario/apartados/<int:pk>/entregar/", ap.apartado_entregar, name="apartado_entregar"),
    path("inventario/apartados/<int:pk>/liberar/", ap.apartado_liberar, name="apartado_liberar"),
    path("inventario/fisico/", co.conteos, name="conteos"),
    path("inventario/fisico/<int:pk>/", co.conteo, name="conteo"),
    path("inventario/fisico/<int:pk>/capturar/", co.conteo_capturar, name="conteo_capturar"),
    path("inventario/fisico/<int:pk>/quitar/<int:partida_pk>/", co.conteo_quitar, name="conteo_quitar"),
    path("inventario/fisico/<int:pk>/cerrar/", co.conteo_aplicar, name="conteo_aplicar"),
    path("inventario/fisico/<int:pk>/cancelar/", co.conteo_cancelar, name="conteo_cancelar"),
    path("inventario/reporte/", rep.reporte, name="reporte"),
    path("inventario/marcas/", cat.marcas, name="marcas"),
    path("inventario/marcas/<int:pk>/", cat.marcas, name="marca"),
    path("inventario/ubicaciones/", cat.ubicaciones, name="ubicaciones"),
    path("inventario/ubicaciones/<int:pk>/", cat.ubicaciones, name="ubicacion"),
    path("productos/<int:producto_pk>/kardex/", mov.producto_kardex, name="producto_kardex"),
    path("movimientos/", mov.movimientos, name="movimientos"),
    path("no-inventariado/", noinv.lista, name="no_inventariado"),
    path("no-inventariado/<int:pk>/", noinv.detalle, name="no_inventariado_detalle"),
    path("no-inventariado/<int:pk>/entrada/", noinv.entrada, name="no_inventariado_entrada"),
    path("no-inventariado/<int:pk>/salida/", noinv.salida, name="no_inventariado_salida"),
    path("no-inventariado/<int:pk>/convertir/", noinv.convertir, name="no_inventariado_convertir"),
    path("no-inventariado/<int:pk>/salidas/<int:mov_pk>/avanzar/", noinv.avanzar, name="no_inventariado_avanzar"),
    path("no-inventariado/<int:pk>/salidas/<int:mov_pk>/cancelar/", noinv.cancelar, name="no_inventariado_cancelar"),
]
