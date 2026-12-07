"""Rutas de las pruebas de djangom.portal: el portal, el CRM, el admin y un login interno, como en un proyecto real.
`entrar_interno` deja a un usuario del CRM con su sesión de Django, para las capturas."""

from django.contrib import admin
from django.contrib.auth import get_user_model, login
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.urls import include, path
from django.utils.html import escape


def entrar_interno(request, pk=None):
    if pk is None:
        return HttpResponse("login")
    login(request, get_object_or_404(get_user_model(), pk=pk), backend="django.contrib.auth.backends.ModelBackend")
    return redirect(request.GET.get("next") or "/crm/portal/")


def marco(request):
    """Capturas: `?url=/portal/&anchos=320,390` pinta la página en un iframe por ancho."""
    url = escape(request.GET.get("url", "/crm/portal/"))
    anchos = [int(a) for a in request.GET.get("anchos", "320,390").split(",")]
    marcos = "".join(
        f'<iframe src="{url}" width="{a}" height="860" style="border:1px solid #999;margin:8px"></iframe>' for a in anchos
    )
    return HttpResponse(f"<!doctype html><html><body style='margin:0;background:#ddd'>{marcos}</body></html>")


urlpatterns = [
    path("portal/", include("djangom.portal.urls")),
    path("crm/portal/", include("djangom.portal.urls_crm")),
    path("contactos/", include("djangom.contactos.urls")),
    path("adjuntos/", include("djangom.adjuntos.urls")),
    path("admin/", admin.site.urls),
    path("entrar/", entrar_interno, name="login"),
    path("entrar/<int:pk>/", entrar_interno),
    path("marco/", marco),
]
