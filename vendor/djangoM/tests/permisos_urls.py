"""Rutas y vistas mínimas para las pruebas de djangom.permisos (tests/test_permisos.py usa este ROOT_URLCONF)."""

from django.http import HttpResponse
from django.shortcuts import render
from django.urls import path
from django.views import View
from django.views.decorators.http import require_POST

from djangom import permisos
from djangom.web.vistas import responder
from tests.app_prueba.models import Ficha


@permisos.requiere("registros.ver")
def fichas(request):
    titulos = permisos.visibles(request.user, Ficha).order_by("titulo").values_list("titulo", flat=True)
    return HttpResponse("fichas: " + ", ".join(titulos))


@permisos.requiere("registros", "ver")
def ficha(request, pk):
    return HttpResponse(f"ficha {permisos.obtener(request.user, Ficha, pk=pk).titulo}")


@require_POST
@permisos.requiere("registros.editar")
def ficha_editar(request, pk):
    registro = permisos.obtener(request.user, Ficha.objects.select_related("linea"), pk=pk)
    registro.titulo = request.POST["titulo"]
    registro.save(update_fields=["titulo"])
    return responder(request, "/fichas/", "Ficha guardada.")


@permisos.requiere("registros.ver", editar="registros.editar")
def ficha_mixta(request, pk):
    """Se ve con «ver» y se cambia con «editar» en la misma URL (cimejal `requiere(permiso, editar)`)."""
    registro = permisos.obtener(request.user, Ficha, pk=pk)
    if request.method == "POST":
        registro.titulo = request.POST["titulo"]
        registro.save(update_fields=["titulo"])
    return HttpResponse(f"ficha {registro.titulo}")


class FichaMixta(permisos.RequierePermiso, View):
    permiso = "registros.ver"
    permiso_editar = "registros.editar"

    def get(self, request, pk):
        return HttpResponse(f"ficha {permisos.obtener(request.user, Ficha, pk=pk).titulo}")

    def post(self, request, pk):
        registro = permisos.obtener(request.user, Ficha, pk=pk)
        registro.titulo = request.POST["titulo"]
        registro.save(update_fields=["titulo"])
        return HttpResponse("guardada")


@permisos.requiere("ajustes.ver")
def ajustes(request):
    return HttpResponse("ajustes")


class Reportes(permisos.RequierePermiso, View):
    permiso = "reportes.ver"

    def get(self, request):
        return HttpResponse("reportes")


def pagina(request):
    return render(request, "pruebas/permisos.html")


urlpatterns = [
    path("fichas/", fichas, name="fichas"),
    path("fichas/<int:pk>/", ficha, name="ficha"),
    path("fichas/<int:pk>/editar/", ficha_editar, name="ficha_editar"),
    path("fichas/<int:pk>/mixta/", ficha_mixta, name="ficha_mixta"),
    path("fichas/<int:pk>/mixta-clase/", FichaMixta.as_view(), name="ficha_mixta_clase"),
    path("ajustes/", ajustes, name="ajustes"),
    path("reportes/", Reportes.as_view(), name="reportes"),
    path("pagina/", pagina, name="pagina"),
]
