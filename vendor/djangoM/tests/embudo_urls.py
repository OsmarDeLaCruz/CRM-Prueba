"""Rutas de las pruebas de djangom.embudo (tests/test_embudo*.py usan este ROOT_URLCONF) y de sus capturas: entrar
como un usuario y ver una página en iframes de 320 y 390 px dentro de una ventana ancha."""

from django.contrib.auth import get_user_model, login
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import include, path
from django.utils.html import escape


def entrar(request, pk=None):
    if pk is None:
        return HttpResponse("login")
    login(request, get_object_or_404(get_user_model(), pk=pk), backend="django.contrib.auth.backends.ModelBackend")
    return redirect(request.GET.get("next") or "/oportunidades/")


def marco(request):
    """Capturas: `?url=/oportunidades/&anchos=320,390` pinta la página en un iframe por ancho."""
    url = escape(request.GET.get("url", "/oportunidades/"))
    anchos = [int(a) for a in request.GET.get("anchos", "320,390").split(",")]
    alto = int(request.GET.get("alto", "900"))
    marcos = "".join(
        f'<iframe src="{url}" width="{a}" height="{alto}" style="border:1px solid #999;margin:8px"></iframe>'
        for a in anchos
    )
    return HttpResponse(f"<!doctype html><html><body style='margin:0;background:#ddd'>{marcos}</body></html>")


urlpatterns = [
    path("oportunidades/", include("djangom.embudo.urls")),
    path("contactos/", include("djangom.contactos.urls")),
    path("adjuntos/", include("djangom.adjuntos.urls")),
    path("actividades/", include("djangom.actividades.urls")),
    path("entrar/", entrar, name="login"),
    path("entrar/<int:pk>/", entrar),
    path("marco/", marco),
]
