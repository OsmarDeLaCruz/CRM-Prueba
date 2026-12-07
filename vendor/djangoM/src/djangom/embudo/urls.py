"""URLs del embudo: `path("oportunidades/", include("djangom.embudo.urls"))` en el urls.py del proyecto."""

from django.urls import path

from . import vistas
from .importaciones import VistaImportarOportunidades
from .tablero import TableroEmbudo
from .vistas_indicadores import tablero_indicadores

app_name = "djangom_embudo"

urlpatterns = [
    *TableroEmbudo.rutas("tablero"),  # «» (tablero) y «mover/» (tablero_mover)
    path("lista/", vistas.lista, name="lista"),
    path("indicadores/", tablero_indicadores, name="indicadores"),
    path("exportar/", vistas.exportar, name="exportar"),
    path("importar/", VistaImportarOportunidades.as_view(), name="importar"),
    path("nueva/", vistas.nueva, name="nueva"),
    path("<int:pk>/", vistas.detalle, name="detalle"),
    path("<int:pk>/editar/", vistas.editar, name="editar"),
    path("<int:pk>/etapa/", vistas.mover, name="mover"),
    path("<int:pk>/ganar/", vistas.ganar, name="ganar"),
    path("<int:pk>/perder/", vistas.perder, name="perder"),
    path("<int:pk>/reabrir/", vistas.reabrir, name="reabrir"),
    path("<int:pk>/documento/", vistas.crear_documento, name="crear_documento"),
    path("<int:pk>/documento/quitar/", vistas.quitar_documento, name="quitar_documento"),
]
