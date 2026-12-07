"""Rutas de las pruebas de djangom.proyectos y de sus capturas: entrar como un usuario y ver una página en iframes de 320
y 390 px dentro de una ventana ancha."""

from django.contrib.auth import get_user_model, login
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import include, path
from django.utils.html import escape


def entrar(request, pk=None):
    if pk is None:
        return HttpResponse("login")
    login(request, get_object_or_404(get_user_model(), pk=pk), backend="django.contrib.auth.backends.ModelBackend")
    return redirect(request.GET.get("next") or "/proyectos/")


def marco(request):
    url = escape(request.GET.get("url", "/proyectos/"))
    anchos = [int(a) for a in request.GET.get("anchos", "320,390").split(",")]
    marcos = "".join(
        f'<iframe src="{url}" width="{a}" height="900" style="border:1px solid #999;margin:8px"></iframe>'
        for a in anchos
    )
    return HttpResponse(f"<!doctype html><html><body style='margin:0;background:#ddd'>{marcos}</body></html>")


urlpatterns = [
    path("proyectos/", include("djangom.proyectos.urls")),
    path("contactos/", include("djangom.contactos.urls")),
    path("actividades/", include("djangom.actividades.urls")),
    path("adjuntos/", include("djangom.adjuntos.urls")),
    path("entrar/", entrar, name="login"),
    path("entrar/<int:pk>/", entrar),
    path("marco/", marco),
]
