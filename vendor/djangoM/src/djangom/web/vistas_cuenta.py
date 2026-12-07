"""Pantallas de la cuenta propia: «Mi cuenta» y «Cambiar mi contraseña» (servicio en djangom.web.cuenta).

    path("cuenta/", include("djangom.web.urls_cuenta")),   # nombres: mi_cuenta y cambiar_contrasena

`cambiar_contrasena` es el nombre que espera CambioDeContrasenaMiddleware (WEB_URL_CAMBIAR_CONTRASENA): con una
contraseña temporal, la cuenta queda aquí hasta cambiarla. Plantillas `registration/mi_cuenta.html` y
`registration/cambiar_contrasena.html` (sobre `registration/caja.html`); el proyecto pone las suyas antes en TEMPLATES.

Las dos escriben por el ejecutor (`web.guardar_mis_datos` y `web.cambiar_contrasena`, en `djangom.web.acciones`): piden
djangom.acciones instalado.
"""

from django import forms
from django.conf import settings
from django.contrib.auth import update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.shortcuts import render, resolve_url
from django.urls import reverse
from django.views.decorators.cache import never_cache

from djangom import acciones

from .contrasena_temporal import confirmar_marca, quitar_contrasena_temporal
from .vistas import destino_seguro, responder


def _contrasena(etiqueta: str, autocompletar: str, **kwargs) -> forms.CharField:
    return forms.CharField(
        label=etiqueta, strip=False, widget=forms.PasswordInput(attrs={"autocomplete": autocompletar}), **kwargs
    )


class MiCuentaForm(forms.Form):
    """Lo que la persona puede cambiar de sí misma. Rol, estado y permisos no son campos: lo que llegue con esos
    nombres en el POST se ignora."""

    nombre = forms.CharField(label="Nombre", max_length=150)
    apellidos = forms.CharField(label="Apellidos", max_length=150, required=False)
    correo = forms.EmailField(label="Correo", max_length=254, required=False)
    usuario = forms.CharField(
        label="Usuario", max_length=150, help_text="Con este nombre entras: si lo cambias, usa el nuevo desde ahora."
    )
    contrasena_actual = _contrasena(
        "Contraseña actual", "current-password", required=False, help_text="Solo si cambias el correo o el usuario."
    )


class CambiarContrasenaForm(forms.Form):
    contrasena_actual = _contrasena("Contraseña actual", "current-password")
    nueva = _contrasena("Contraseña nueva", "new-password")
    confirmacion = _contrasena("Repite la contraseña nueva", "new-password")


def _pasar_errores(form, error: ValidationError) -> None:
    for campo, mensajes in error.message_dict.items():
        form.add_error(campo if campo in form.fields else None, mensajes)


def _ejecutar(form, nombre: str, usuario, datos: dict) -> bool:
    """Corre la acción; si la rechaza, sus errores quedan en el formulario con su campo."""
    try:
        acciones.ejecutar(nombre, usuario, datos)
    except acciones.ReglaDeNegocio as error:
        causa = error.original
        if isinstance(causa, ValidationError) and hasattr(causa, "error_dict"):
            _pasar_errores(form, causa)
        else:
            form.add_error(None, error.mensaje)
        return False
    except acciones.EntradaInvalida as error:
        form.add_error(None, " ".join(e["mensaje"] for e in error.errores) or error.mensaje)
        return False
    return True


@login_required
@never_cache
def mi_cuenta(request):
    cuenta = request.user
    plantilla = "registration/mi_cuenta.html"
    if request.method != "POST":
        inicial = {
            "nombre": getattr(cuenta, "first_name", ""),
            "apellidos": getattr(cuenta, "last_name", ""),
            "correo": getattr(cuenta, cuenta.get_email_field_name(), "") or "",
            "usuario": cuenta.get_username(),
        }
        return render(request, plantilla, {"form": MiCuentaForm(initial=inicial)})
    form = MiCuentaForm(request.POST)
    if form.is_valid():
        antes = cuenta.get_username()
        if _ejecutar(form, "web.guardar_mis_datos", cuenta, form.cleaned_data):
            cuenta.refresh_from_db()
            texto = "Tus datos se guardaron."
            if cuenta.get_username() != antes:
                texto += f" Desde ahora entras con el usuario «{cuenta.get_username()}»."
            return responder(request, reverse("mi_cuenta"), texto)
    return responder(request, reverse("mi_cuenta"), "Revisa los datos.", ok=False, form=form, plantilla=plantilla)


@login_required
@never_cache
def cambiar_contrasena(request):
    plantilla = "registration/cambiar_contrasena.html"
    contexto = {"obligatorio": confirmar_marca(request)}
    if request.method != "POST":
        return render(request, plantilla, {"form": CambiarContrasenaForm(), **contexto})
    form = CambiarContrasenaForm(request.POST)
    if form.is_valid():
        datos = form.cleaned_data
        entrada = {"actual": datos["contrasena_actual"], "nueva": datos["nueva"], "repite": datos["confirmacion"]}
        if _ejecutar(form, "web.cambiar_contrasena", request.user, entrada):
            request.user.refresh_from_db()
            quitar_contrasena_temporal(request.user, request)
            update_session_auth_hash(request, request.user)
            defecto = destino_seguro(request, resolve_url(settings.LOGIN_REDIRECT_URL))
            return responder(request, defecto, "Tu contraseña se cambió.")
    return responder(
        request, request.path, "Revisa los datos.", ok=False, form=form, plantilla=plantilla, contexto=contexto
    )
