"""Rutas de clientes, proveedores, productos e importación (namespace «catalogos»)."""

from django.urls import path

from . import vistas_clientes as cli
from . import vistas_contactos as con
from . import vistas_historicos as historicos
from . import vistas_importar as imp
from . import vistas_productos as pro
from . import vistas_proveedores as prv
from . import vistas_solicitudes as sol

urlpatterns = [
    path("clientes/", cli.listado, name="clientes"),
    path("clientes/nuevo/", cli.nuevo, name="cliente_nuevo"),
    path("clientes/rapido/", cli.rapida, name="cliente_rapido"),
    path("clientes/<int:pk>/", cli.detalle, name="cliente_detalle"),
    path("clientes/<int:pk>/editar/", cli.editar, name="cliente_editar"),
    path("clientes/<int:pk>/activo/", cli.activo, name="cliente_activo"),
    path("proveedores/", prv.listado, name="proveedores"),
    path("proveedores/nuevo/", prv.nuevo, name="proveedor_nuevo"),
    path("proveedores/rapido/", prv.rapida, name="proveedor_rapido"),
    path("proveedores/<int:pk>/", prv.detalle, name="proveedor_detalle"),
    path("proveedores/<int:pk>/editar/", prv.editar, name="proveedor_editar"),
    path("proveedores/<int:pk>/activo/", prv.activo, name="proveedor_activo"),
    path("contactos/<int:pk>/personas/nueva/", con.persona_nueva, name="persona_nueva"),
    path("personas/<int:pk>/", con.persona_editar, name="persona_editar"),
    path("personas/<int:pk>/quitar/", con.persona_quitar, name="persona_quitar"),
    path("contactos/<int:pk>/direcciones/nueva/", con.direccion_nueva, name="direccion_nueva"),
    path("direcciones/<int:pk>/", con.direccion_editar, name="direccion_editar"),
    path("direcciones/<int:pk>/quitar/", con.direccion_quitar, name="direccion_quitar"),
    path("productos/", pro.listado, name="productos"),
    path("productos/nuevo/", pro.nuevo, name="producto_nuevo"),
    path("productos/solicitar/", sol.solicitar, name="producto_solicitar"),
    path("productos/<int:pk>/", pro.detalle, name="producto_detalle"),
    path("productos/<int:pk>/editar/", pro.editar, name="producto_editar"),
    path("productos/<int:pk>/equivalencias/nueva/", pro.equivalencia_nueva, name="equivalencia_nueva"),
    path("equivalencias/<int:pk>/quitar/", pro.equivalencia_quitar, name="equivalencia_quitar"),
    path("importar/", imp.inicio, name="importar"),
    path("importar/clientes/", imp.VistaClientes.as_view(), name="importar_clientes"),
    path("importar/proveedores/", imp.VistaProveedores.as_view(), name="importar_proveedores"),
    path("importar/productos/", imp.VistaProductos.as_view(), name="importar_productos"),
    path("importar/fotos/", imp.importar_fotos, name="importar_fotos"),
    path("importar/cotizaciones-historicas/", imp.VistaCotizacionesHistoricas.as_view(),
         name="importar_cotizaciones_historicas"),
    path("importar/ot-historicas/", imp.VistaOrdenesHistoricas.as_view(), name="importar_ot_historicas"),
    path("importar/equipos-entregados/", imp.VistaEquiposEntregados.as_view(), name="importar_equipos"),
    path("importar/plantilla/<str:tipo>/", imp.plantilla, name="importar_plantilla"),
    path("historicos/", historicos.lista, name="historicos"),
]
