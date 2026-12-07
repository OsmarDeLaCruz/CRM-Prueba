"""Pantallas del marco: páginas en construcción, selector de empresa, color de fondo, barra fija, portal y contraseña.

Inicio, buscador global y aviso de pendientes viven en vistas_inicio.py."""

from django.contrib import messages
from django.contrib.auth import views as auth_views
from django.core.exceptions import ValidationError
from django.http import HttpResponse
from django.shortcuts import render
from django.urls import reverse_lazy
from django.views.decorators.http import require_POST
from djangom import permisos
from djangom.permisos import requiere
from djangom.web.contrasena_temporal import quitar_contrasena_temporal
from djangom.web.vistas import es_htmx, quiere_json, volver

from .empresa import elegir_empresa, empresas_de
from .marco import NOMBRE_AREA
from .models import FichaUsuario, RazonSocial, color_valido


def en_construccion(request, entrada, area):
    if not permisos.puede(request.user, entrada.modulo, "ver"):
        return permisos.sin_permiso(request, modulo=entrada.modulo)
    return render(request, "nucleo/en_construccion.html", {"entrada": entrada, "area": NOMBRE_AREA.get(area, "")})


@require_POST
def cambiar_fondo(request):
    """Color de fondo de la propia cuenta: un color base («#rrggbb») o vacío para volver al de la empresa."""
    campo = "color_otro" if request.POST.get("usar_otro") else "color"
    elegido = request.POST.get(campo, "").strip().lower()
    try:
        color_valido(elegido) if elegido else None
    except ValidationError:
        messages.error(request, "Ese color no es válido.")
    else:
        FichaUsuario.objects.update_or_create(usuario=request.user, defaults={"color_fondo": elegido})
    return volver(request, "/")


@require_POST
def cambiar_tema(request):
    """Modo oscuro («1») o claro («0») de la propia cuenta. Se recuerda en su ficha y vale en cualquier navegador."""
    oscuro = request.POST.get("oscuro") == "1"
    FichaUsuario.objects.update_or_create(usuario=request.user, defaults={"tema_oscuro": oscuro})
    return volver(request, "/")


@require_POST
def cambiar_barra(request):
    """Barra lateral fija («1») o suelta («0», el riel que se abre al pasar) de la propia cuenta. nucleo.js ya cambió
    la página: a él le basta un 204; sin JS, de vuelta a la página."""
    fija = request.POST.get("fija") != "0"
    FichaUsuario.objects.update_or_create(usuario=request.user, defaults={"barra_fija": fija})
    if es_htmx(request) or quiere_json(request):
        return HttpResponse(status=204)
    return volver(request, "/")


@require_POST
def cambiar_empresa(request):
    valor = request.POST.get("empresa", "")
    empresa = RazonSocial.objects.activas().filter(pk=valor).first() if valor.isdigit() else None
    asignadas = empresas_de(request.user)
    if valor and empresa is None:
        messages.error(request, "Esa razón social no existe o está desactivada.")
    elif asignadas is not None and empresa not in asignadas:
        messages.error(request, "Tu cuenta no tiene asignada esa empresa.")
    else:
        elegir_empresa(request, empresa)
    return volver(request, "/")


@requiere("portal.ver")
def portal(request):
    return render(request, "nucleo/portal.html")


class CambiarContrasena(auth_views.PasswordChangeView):
    template_name = "nucleo/contrasena.html"
    success_url = reverse_lazy("inicio")

    def form_valid(self, form):
        respuesta = super().form_valid(form)
        quitar_contrasena_temporal(self.request.user, self.request)
        messages.success(self.request, "Se cambió tu contraseña.")
        return respuesta
