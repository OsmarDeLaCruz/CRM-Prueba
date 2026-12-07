"""Rutas y vistas mínimas para las pruebas de djangom.web (tests/test_web.py usa ROOT_URLCONF = "tests.web_urls")."""

from django import forms
from django.contrib import messages
from django.contrib.auth.decorators import login_not_required
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse
from django.shortcuts import redirect, render
from django.urls import include, path, reverse
from django.views.decorators.http import require_POST

from djangom.web.contrasena_temporal import quitar_contrasena_temporal
from djangom.web.vistas import Entrar, Salir, admin_entrar, errores_de, responder


class RegistroForm(forms.Form):
    nombre = forms.CharField(label="Nombre")
    cantidad = forms.IntegerField(label="Cantidad", required=False)

    def clean(self):
        datos = super().clean()
        if datos.get("nombre") == "repetido":
            raise forms.ValidationError("Ya existe un registro con ese nombre.")
        return datos


def _pagina(request, texto: str) -> HttpResponse:
    """Una página con los avisos pendientes de messages, para ver qué le llega al usuario."""
    avisos = "".join(f'<p class="aviso">{m}</p>' for m in messages.get_messages(request))
    return HttpResponse(f"{texto}{avisos}")


def inicio(request):
    return _pagina(request, "inicio")


def registros(request):
    return _pagina(request, "registros")


def registro(request, pk):
    return _pagina(request, f"registro {pk}")


def formulario(request, plantilla=None):
    """La misma vista de diálogo para fetch (JSON), htmx y un formulario normal: solo responde con `responder`."""
    if request.method != "POST":
        return render(request, plantilla or "pruebas/dialogo.html", {"form": RegistroForm()})
    form = RegistroForm(request.POST, prefix=request.GET.get("prefijo"))
    if not form.is_valid():
        return responder(request, reverse("registros"), errores_de(form), ok=False, form=form, plantilla=plantilla)
    return responder(
        request, reverse("registros"), f"Registro {form.cleaned_data['nombre']} guardado.", datos={"id": 7}
    )


@require_POST
def borrar(request, pk):
    return responder(request, reverse("registro", args=[pk]), "Registro borrado.")


def cambiar_contrasena(request):
    if request.method == "POST":
        quitar_contrasena_temporal(request.user, request)
        return redirect("inicio")
    return HttpResponse("cambiar contraseña")


def prohibida(request):
    raise PermissionDenied


@login_not_required
def abierta(request):
    return HttpResponse("abierta")


def publica(request):
    """Sin @login_not_required: solo pasa sin sesión si su nombre está en DJANGOM["WEB_VISTAS_SIN_SESION"]."""
    return HttpResponse("publica")


def admin_indice(request):
    return HttpResponse("admin")


urlpatterns = [
    path("", inicio, name="inicio"),
    path("entrar/", Entrar.as_view(), name="login"),
    path("salir/", Salir.as_view(), name="logout"),
    path("admin/login/", admin_entrar),
    path("admin/", include(([path("", admin_indice, name="index")], "admin"))),
    path("", include("djangom.web.urls")),
    path("registros/", registros, name="registros"),
    path("registros/nuevo/", formulario, {"plantilla": "pruebas/dialogo.html"}, name="registro_nuevo"),
    path("registros/rapido/", formulario, name="registro_rapido"),
    path("registros/<int:pk>/", registro, name="registro"),
    path("registros/<int:pk>/borrar/", borrar, name="registro_borrar"),
    path("cuenta/contrasena/", cambiar_contrasena, name="cambiar_contrasena"),
    path("prohibida/", prohibida, name="prohibida"),
    path("abierta/", abierta, name="abierta"),
    path("publica/", publica, name="publica"),
]
