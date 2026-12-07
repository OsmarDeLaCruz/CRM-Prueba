"""Rutas para las pruebas de la vista de djangom.importar (tests/test_importar.py)."""

from django.http import HttpResponse
from django.urls import path

from djangom.importar.vistas import VistaImportar
from tests.app_prueba.importaciones import ImportarRegistros

urlpatterns = [
    path("importar/", VistaImportar.as_view(importacion=ImportarRegistros, url_exito="/listo/"), name="importar"),
    path(
        "importar-saltando/",
        VistaImportar.as_view(importacion=ImportarRegistros, permitir_saltar_errores=True, titulo="Importar registros"),
        name="importar_saltando",
    ),
    path("listo/", lambda request: HttpResponse("listo"), name="listo"),
]
