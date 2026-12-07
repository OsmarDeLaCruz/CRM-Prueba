"""URLconf de tests/test_sinconexion*.py: la app montada como en un CRM, una captura con foto que guarda una Nota y las
páginas del día."""

from django import forms
from django.contrib.auth import logout
from django.contrib.auth.decorators import login_not_required
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.urls import include, path

from djangom.sinconexion import clave_de, idempotente
from djangom.web.middleware import respuesta_sin_sesion
from djangom.web.vistas import errores_de, responder
from tests.app_prueba.models import Nota


class Captura(forms.Form):
    titulo = forms.CharField(label="Título", max_length=200)
    foto = forms.FileField(required=False)

    def clean_titulo(self):
        if self.cleaned_data["titulo"] == "malo":
            raise forms.ValidationError("Ese título no vale.")
        return self.cleaned_data["titulo"]


def paginas(usuario):
    return ["/sc/ficha/1/", "/sc/ficha/2/", "https://otro.sitio/x/", "//otro.sitio/y/"]


@idempotente
def captura(request):
    if not request.user.is_authenticated:
        return respuesta_sin_sesion(request, "/entrar/")
    if request.method != "POST":
        return render(request, "pruebas/sc_captura.html")
    form = Captura(request.POST, request.FILES)
    if not form.is_valid():
        return responder(request, "/sc/captura/", errores_de(form), ok=False, form=form)
    foto = form.cleaned_data["foto"]
    detalle = f"{foto.name}|{foto.size}|{foto.content_type}" if foto else ""
    Nota.objects.create(texto=form.cleaned_data["titulo"], detalle=detalle, telefono=clave_de(request)[:40])
    return responder(request, "/sc/captura/", "Guardado.")


@idempotente
def varios(request):
    """Archivos múltiples, select múltiple y casilla: lo que `corregir()` debe devolver tal cual al formulario."""
    if not request.user.is_authenticated:
        return respuesta_sin_sesion(request, "/entrar/")
    if request.method != "POST":
        return render(request, "pruebas/sc_varios.html")
    form = Captura(request.POST)
    if not form.is_valid():
        return responder(request, "/sc/varios/", errores_de(form), ok=False, form=form)
    fotos = ",".join(f.name for f in request.FILES.getlist("fotos"))
    etiquetas = ",".join(request.POST.getlist("etiquetas"))
    detalle = f"{fotos}|{etiquetas}|{request.POST.get('urgente', '')}"
    Nota.objects.create(texto=form.cleaned_data["titulo"], detalle=detalle)
    return responder(request, "/sc/varios/", "Guardado.")


def ficha(request, numero):
    if not request.user.is_authenticated:
        return respuesta_sin_sesion(request, "/entrar/")
    return render(request, "pruebas/sc_ficha.html", {"numero": numero})


# La prueba de la reserva vencida detiene aquí la primera corrida («entro» avisa, «seguir» la suelta).
PAUSA = {"entro": None, "seguir": None}


@idempotente
def lenta(request):
    Nota.objects.create(texto=request.POST["titulo"])
    seguir = PAUSA["seguir"]
    if seguir is not None:
        PAUSA["seguir"] = None
        PAUSA["entro"].set()
        seguir.wait(30)
    return responder(request, "/sc/lenta/", "Guardado.")


@idempotente
def redirige(request):
    """Una vista que termina en redirect(): a la cola le llega como 200 JSON con `redirigir`."""
    form = Captura(request.POST)
    if not form.is_valid():
        return responder(request, "/sc/redirige/", errores_de(form), ok=False, form=form)
    Nota.objects.create(texto=form.cleaned_data["titulo"])
    return redirect("/sc/ficha/7/")


@login_not_required
def publica(request):
    """Una página con el cascarón y sin sesión (data-usuario vacío)."""
    return render(request, "pruebas/sc_ficha.html", {"numero": 0})


@login_not_required
def portal(request):
    """Un portal cautivo (o una vista sin @idempotente): 200 en HTML a cualquier POST, sin X-DM-Envio."""
    return HttpResponse("<!doctype html><title>Wi-Fi</title><p>Acepta los términos</p>")


def secreta(request):
    respuesta = HttpResponse("<!doctype html><title>Secreta</title><p>no se guarda</p>")
    respuesta["Cache-Control"] = "no-store"
    return respuesta


@login_not_required
def entrar(request):
    return HttpResponse("<!doctype html><title>Entrar</title><p>login</p>")


def salir(request):
    logout(request)
    return redirect("/entrar/")


urlpatterns = [
    path("sinconexion/", include("djangom.sinconexion.urls")),
    path("sc/captura/", captura, name="sc_captura"),
    path("sc/varios/", varios, name="sc_varios"),
    path("sc/ficha/<int:numero>/", ficha, name="sc_ficha"),
    path("sc/secreta/", secreta, name="sc_secreta"),
    path("sc/portal/", portal, name="sc_portal"),
    path("sc/lenta/", lenta, name="sc_lenta"),
    path("sc/redirige/", redirige, name="sc_redirige"),
    path("sc/publica/", publica, name="sc_publica"),
    path("sc/salir/", salir, name="sc_salir"),
    path("entrar/", entrar, name="login"),
]
