"""Lo de tests/permisos_matriz_urls.py más dos errores a propósito: una ficha que enseña el costo a todos (HTML y
Excel) y una página con un botón a Ajustes que ve quien no puede entrar. La matriz los tiene que atrapar."""

from io import BytesIO

from django.http import HttpResponse
from django.urls import path
from openpyxl import Workbook

from djangom import permisos
from tests.app_prueba.models import Ficha
from tests.permisos_matriz_urls import COSTO
from tests.permisos_matriz_urls import urlpatterns as limpias


@permisos.requiere("registros.ver")
def costo(request):
    return HttpResponse(f"<p>Ficha</p><p class='costo'>{COSTO}</p>")


@permisos.requiere("registros.ver")
def costo_excel(request):
    libro = Workbook()
    libro.active.append(["Ficha", float(COSTO)])
    salida = BytesIO()
    libro.save(salida)
    return HttpResponse(salida.getvalue(), content_type="application/vnd.ms-excel")


@permisos.requiere("registros.ver")
def botones(request):
    # La ficha de verdad: en Postgres las secuencias no vuelven a 1 y una pk fija daría 404 a quien sí puede editar.
    pk = Ficha.objects.order_by("pk").values_list("pk", flat=True).first()
    return HttpResponse(
        '<a href="/fichas/">Fichas</a> <a href="/ajustes/" aria-label="Ajustes">⚙</a>'
        '<div hidden><a href="/ajustes/?oculto=1">Oculto</a></div><template><a href="/no-existe/">t</a></template>'
        f'<form method="post" action="/fichas/{pk}/editar/"><button>Guardar</button></form>'
        '<a href="https://ejemplo.test/x">fuera</a> <a href="#arriba">arriba</a>'
    )


urlpatterns = [
    path("costo/", costo, name="costo"),
    path("costo.xlsx", costo_excel, name="costo_excel"),
    path("botones/", botones, name="botones"),
    *limpias,
]
