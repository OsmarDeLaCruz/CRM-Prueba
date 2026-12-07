"""Autorizadores de compras (enlazados desde Configuración): quién completa la doble firma y hasta qué monto.

Ver pide «configuracion.ver»; guardar, «configuracion.editar». Nada se borra: se desactiva.
"""

from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from djangom.permisos import requiere
from djangom.web.vistas import responder

from . import servicios
from .forms_compras import AutorizadorForm
from .models import Autorizador


@requiere("configuracion.ver")
def autorizadores(request):
    lista = Autorizador.objects.select_related("usuario").order_by("-activo", "usuario__first_name")
    return render(request, "abasto/compras/autorizadores.html", {"autorizadores": lista})


@requiere("configuracion.ver", editar="configuracion.editar")
def autorizador_form(request, pk=None):
    autorizador = get_object_or_404(Autorizador.objects.select_related("usuario"), pk=pk) if pk else None
    form = AutorizadorForm(request.POST or None, instance=autorizador)
    if request.method == "POST" and form.is_valid():
        try:
            hecho = servicios.guardar_autorizador(autorizador, request.user, form.cleaned_data)
        except ValidationError as error:
            for campo, mensajes in error.message_dict.items():
                form.add_error(campo if campo in form.fields else None, mensajes)
        else:
            nombre = hecho.usuario.get_full_name() or hecho.usuario.get_username()
            return responder(request, reverse("compras:autorizadores"), f"Se guardó a {nombre} como autorizador.")
    titulo = f"Editar a {autorizador}" if autorizador else "Nuevo autorizador de compras"
    return render(request, "abasto/compras/autorizador_form.html", {"form": form, "titulo": titulo},
                  status=422 if form.is_bound else 200)  # fmt: skip
