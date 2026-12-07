"""URLconf de tests/test_firmas_sinconexion_navegador.py: las rutas de tests/sinconexion_urls.py más una captura sin
conexión con firma obligatoria, cuya vista es `@idempotente` y guarda la Firma con el servicio de firmas."""

from django import forms
from django.shortcuts import get_object_or_404, render
from django.urls import path

from djangom.firmas import servicios
from djangom.firmas.forms import CampoFirma
from djangom.sinconexion import idempotente
from djangom.web.middleware import respuesta_sin_sesion
from djangom.web.vistas import errores_de, responder
from tests import sinconexion_urls
from tests.app_prueba.models import Ficha


class FirmaSinConexion(forms.Form):
    nombre = forms.CharField(label="Nombre de quien firma", max_length=160)
    firma = CampoFirma(label="Firma del cliente")


@idempotente
def firmar(request, pk):
    if not request.user.is_authenticated:
        return respuesta_sin_sesion(request, "/entrar/")
    ficha = get_object_or_404(Ficha, pk=pk)
    ruta = f"/sc/firma/{ficha.pk}/"
    if request.method != "POST":
        return render(request, "pruebas/sc_firma.html", {"form": FirmaSinConexion(), "ruta": ruta})
    form = FirmaSinConexion(request.POST)
    if not form.is_valid():
        return responder(request, ruta, errores_de(form), ok=False, form=form)
    servicios.firmar(
        ficha,
        request.user,
        rol="cliente",
        nombre=form.cleaned_data["nombre"],
        captura=form.cleaned_data["firma"],
        ip=request.META.get("REMOTE_ADDR", ""),
        user_agent=request.headers.get("User-Agent", ""),
    )
    return responder(request, ruta, "Firma guardada.")


urlpatterns = [
    *sinconexion_urls.urlpatterns,
    path("sc/firma/<int:pk>/", firmar, name="sc_firma"),
]
