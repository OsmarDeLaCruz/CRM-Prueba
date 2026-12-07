from django.urls import path

from . import vistas_comisiones as v

urlpatterns = [
    path("comisiones/", v.comisiones, name="comisiones"),
    path("comisiones/cerrar/", v.cerrar, name="comisiones_cerrar"),
    path("comisiones/<int:pk>/pagar/", v.pagar, name="comision_pagar"),
    path("comisiones/esquemas/", v.esquemas, name="esquemas"),
    path("comisiones/esquemas/nuevo/", v.esquema_form, name="esquema_nuevo"),
    path("comisiones/esquemas/<int:pk>/", v.esquema_form, name="esquema_editar"),
]
