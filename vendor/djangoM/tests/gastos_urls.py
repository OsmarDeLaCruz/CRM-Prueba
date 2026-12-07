"""Rutas de las pruebas de djangom.gastos y de sus capturas: entrar como un usuario y ver una página en iframes de 320 y 390 px
dentro de una ventana ancha."""

from django.contrib.auth import get_user_model, login
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import include, path
from django.utils.html import escape


def entrar(request, pk=None):
    if pk is None:
        return HttpResponse("login")
    login(request, get_object_or_404(get_user_model(), pk=pk), backend="django.contrib.auth.backends.ModelBackend")
    return redirect(request.GET.get("next") or "/gastos/")


def marco(request):
    url = escape(request.GET.get("url", "/gastos/"))
    anchos = [int(a) for a in request.GET.get("anchos", "320,390").split(",")]
    marcos = "".join(
        f'<iframe src="{url}" width="{a}" height="900" style="border:1px solid #999;margin:8px"></iframe>'
        for a in anchos
    )
    return HttpResponse(f"<!doctype html><html><body style='margin:0;background:#ddd'>{marcos}</body></html>")


urlpatterns = [
    path("gastos/", include("djangom.gastos.urls")),
    path("entrar/", entrar, name="login"),
    path("entrar/<int:pk>/", entrar),
    path("marco/", marco),
]
