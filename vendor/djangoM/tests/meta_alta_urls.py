"""Rutas de las pruebas en navegador del alta de WhatsApp: el módulo, el doble del SDK de Facebook y la pantalla
de entrada."""

from pathlib import Path

from django.http import HttpResponse
from django.urls import include, path

from tests.plataforma_urls import pantalla_de_entrada

SDK_DOBLE = Path(__file__).parent / "fixtures" / "meta" / "sdk_facebook_doble.js"


def sdk_doble(request):
    return HttpResponse(SDK_DOBLE.read_text(encoding="utf-8"), content_type="text/javascript; charset=utf-8")


urlpatterns = [
    path("meta/", include("djangom.meta.urls")),
    path("bandeja/", include("djangom.bandeja.urls")),
    path("contactos/", include("djangom.contactos.urls")),
    path("adjuntos/", include("djangom.adjuntos.urls")),
    path("entrar/", pantalla_de_entrada, name="login"),
    path("pruebas/sdk-facebook.js", sdk_doble),
]
