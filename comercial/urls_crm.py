"""Rutas del CRM, el forecast y la configuración del embudo (se incluyen en comercial/urls.py)."""

from django.urls import path
from djangom.tablero import vistas as tablero

from . import vistas_crm as v
from . import vistas_embudo as e
from .tablero_crm import TableroCrm
from .vistas_forecast import forecast_directivo

urlpatterns = [
    path("crm/", v.lista, name="crm"),
    path("crm/exportar/", v.exportar, name="crm_exportar"),
    path("crm/tablero/", v.lista, {"vista": "tablero"}, name="crm_tablero"),
    path("crm/tablero/mover/", tablero.mover, {"tablero": TableroCrm}, name="crm_tablero_mover"),
    path("crm/forecast/", forecast_directivo, name="forecast"),
    path("crm/nueva/", v.nueva, name="oportunidad_nueva"),
    path("crm/<int:pk>/", v.detalle, name="oportunidad_detalle"),
    path("crm/<int:pk>/editar/", v.editar, name="oportunidad_editar"),
    path("crm/<int:pk>/mover/", v.mover, name="oportunidad_mover"),
    path("crm/<int:pk>/ganar/", v.ganar, name="oportunidad_ganar"),
    path("crm/<int:pk>/perder/", v.perder, name="oportunidad_perder"),
    path("crm/<int:pk>/reabrir/", v.reabrir, name="oportunidad_reabrir"),
    path("crm/<int:pk>/seguimiento/", v.seguimiento, name="oportunidad_seguimiento"),
    path("crm/<int:pk>/ligar/", v.ligar, name="oportunidad_ligar"),
    path("crm/<int:pk>/desligar/", v.desligar, name="oportunidad_desligar"),
    path("crm/<int:pk>/documentos/", v.adjunto_subir, name="oportunidad_adjunto_subir"),
    path("crm/<int:pk>/documentos/<int:adjunto_pk>/", v.adjunto_descargar, name="oportunidad_adjunto"),
    path("crm/<int:pk>/documentos/<int:adjunto_pk>/quitar/", v.adjunto_archivar, name="oportunidad_adjunto_quitar"),
    path("crm/embudo/", e.embudo, name="embudo"),
    path("crm/embudo/etapas/nueva/", e.etapa_form, name="etapa_nueva"),
    path("crm/embudo/etapas/<int:pk>/", e.etapa_form, name="etapa_editar"),
    path("crm/embudo/etapas/<int:pk>/eliminar/", e.etapa_eliminar, name="etapa_eliminar"),
    path("crm/embudo/resultados/nuevo/", e.resultado_form, name="resultado_nuevo"),
    path("crm/embudo/resultados/<int:pk>/", e.resultado_form, name="resultado_editar"),
    path("crm/embudo/resultados/<int:pk>/eliminar/", e.resultado_eliminar, name="resultado_eliminar"),
    path("crm/embudo/motivos-perdida/nuevo/", e.motivo_perdida_form, name="motivo_perdida_nuevo"),
    path("crm/embudo/motivos-perdida/<int:pk>/", e.motivo_perdida_form, name="motivo_perdida_editar"),
    path("crm/embudo/motivos-perdida/<int:pk>/eliminar/", e.motivo_perdida_eliminar, name="motivo_perdida_eliminar"),
    path("crm/embudo/proximas-acciones/nueva/", e.proxima_accion_form, name="proxima_accion_nueva"),
    path("crm/embudo/proximas-acciones/<int:pk>/", e.proxima_accion_form, name="proxima_accion_editar"),
    path("crm/embudo/proximas-acciones/<int:pk>/eliminar/", e.proxima_accion_eliminar, name="proxima_accion_eliminar"),
]
