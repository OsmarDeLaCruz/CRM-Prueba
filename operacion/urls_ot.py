"""Rutas de las órdenes de trabajo (namespace «operacion»)."""

from django.urls import path

from . import vistas_ot as v
from . import vistas_ot_acciones as a
from . import vistas_ot_taller as t

urlpatterns = [
    path("ordenes-trabajo/", v.listado, name="ordenes_trabajo"),
    path("ordenes-trabajo/nueva/", v.nueva, name="ot_nueva"),
    path("ordenes-trabajo/taller/", t.taller, name="ot_taller"),
    path("ordenes-trabajo/<int:pk>/", v.detalle, name="ot_detalle"),
    path("ordenes-trabajo/<int:pk>/editar/", v.editar, name="ot_editar"),
    path("ordenes-trabajo/<int:pk>/pdf/", v.pdf, name="ot_pdf"),
    path("ordenes-trabajo/<int:pk>/estado/", a.estado, name="ot_estado"),
    path("ordenes-trabajo/<int:pk>/terminar/", a.terminar, name="ot_terminar"),
    path("ordenes-trabajo/<int:pk>/cancelar/", a.cancelar, name="ot_cancelar"),
    path("ordenes-trabajo/<int:pk>/equipos/", a.equipo_guardar, name="ot_equipo_nuevo"),
    path("ordenes-trabajo/<int:pk>/equipos/<int:equipo_pk>/", a.equipo_guardar, name="ot_equipo_guardar"),
    path("ordenes-trabajo/<int:pk>/equipos/<int:equipo_pk>/duplicar/", a.equipo_duplicar, name="ot_equipo_duplicar"),
    path("ordenes-trabajo/<int:pk>/equipos/<int:equipo_pk>/quitar/", a.equipo_quitar, name="ot_equipo_quitar"),
    path("ordenes-trabajo/<int:pk>/equipos/<int:equipo_pk>/acta/", a.acta, name="ot_acta"),
    path("ordenes-trabajo/<int:pk>/material/", a.material_agregar, name="ot_material"),
    path("ordenes-trabajo/<int:pk>/material/<int:material_pk>/apartar/", a.material_apartar, name="ot_material_apartar"),
    path("ordenes-trabajo/<int:pk>/material/<int:material_pk>/surtir/", a.material_surtir, name="ot_material_surtir"),
    path("ordenes-trabajo/<int:pk>/material/<int:material_pk>/cancelar/", a.material_cancelar,
         name="ot_material_cancelar"),
    path("ordenes-trabajo/<int:pk>/compra/", a.solicitar_compra, name="ot_compra"),
    path("ordenes-trabajo/<int:pk>/faltante/", a.faltante, name="ot_faltante"),
    path("ordenes-trabajo/<int:pk>/faltante/<int:faltante_pk>/comprar/", a.faltante_comprar, name="ot_faltante_comprar"),
    path("ordenes-trabajo/<int:pk>/faltante/<int:faltante_pk>/atender/", a.faltante_atender, name="ot_faltante_atender"),
    path("ordenes-trabajo/<int:pk>/nota/", a.nota, name="ot_nota"),
    path("ordenes-trabajo/<int:pk>/foto/", a.foto, name="ot_foto"),
    path("ordenes-trabajo/<int:pk>/foto/<int:adjunto_pk>/", a.foto_ver, name="ot_foto_ver"),
]
