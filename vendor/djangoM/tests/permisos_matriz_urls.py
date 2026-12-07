"""Rutas de tests/test_permisos_pruebas.py: las de djangom.permisos (tests/permisos_urls.py), djangom.reportes y
djangom.paleta en un solo URLconf, más una ficha que muestra el costo solo a quien tiene «costos.ver», en HTML y Excel."""

from io import BytesIO

from django.http import HttpResponse
from django.urls import include, path
from openpyxl import Workbook

from djangom import permisos
from tests import permisos_urls

COSTO = "77771.13"


def _costo(usuario) -> str:
    return COSTO if permisos.puede(usuario, "costos.ver") else ""


@permisos.requiere("registros.ver")
def costo(request):
    return HttpResponse(f"<p>Ficha</p><p class='costo'>{_costo(request.user)}</p>")


@permisos.requiere("registros.ver")
def costo_excel(request):
    libro = Workbook()
    libro.active.append(["Ficha", float(_costo(request.user) or 0) or ""])
    salida = BytesIO()
    libro.save(salida)
    return HttpResponse(salida.getvalue(), content_type="application/vnd.ms-excel")


def salud(request):
    return HttpResponse("ok")


urlpatterns = [
    path("salud/", salud),  # sin nombre: la matriz la declara por su URL
    *permisos_urls.urlpatterns,
    path("costo/", costo, name="costo"),
    path("costo.xlsx", costo_excel, name="costo_excel"),
    path("informes/", include("djangom.reportes.urls")),
    path("paleta/", include("djangom.paleta.urls")),
]
