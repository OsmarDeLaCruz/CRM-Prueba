"""Configuración del embudo: etapas (djangom.embudo.Etapa), resultados de seguimiento y próximas acciones.

Leer pide «configuracion.ver» y guardar «configuracion.editar» (Dirección y Administración). Una etapa o un resultado
con historia no se borra: se desactiva.
"""

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db.models import Count
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST
from djangom.embudo.models import Etapa, MotivoPerdida
from djangom.permisos import requiere

from . import servicios as s
from .formularios_crm import EtapaForm, MotivoPerdidaForm, ProximaAccionForm, ResultadoForm
from .models import ProximaAccion, ResultadoSeguimiento


@requiere("configuracion.ver")
def embudo(request):
    return render(request, "comercial/crm/embudo.html", {
        "etapas": Etapa.objects.annotate(n=Count("oportunidades")).order_by("orden", "pk"),
        "resultados": ResultadoSeguimiento.objects.all(),
        "motivos_perdida": MotivoPerdida.objects.all(),
        "proximas_acciones": ProximaAccion.objects.all(),
    })


MASCULINOS = ("resultado", "motivo de pérdida")


def _formulario(request, modelo, form_clase, guardar, pk, plantilla, nombre):
    objeto = get_object_or_404(modelo, pk=pk) if pk else None
    form = form_clase(request.POST or None, instance=modelo.objects.get(pk=pk) if pk else None)
    if request.method == "POST" and form.is_valid():
        datos = {k: form.cleaned_data[k] for k in form_clase._meta.fields}
        try:
            objeto = guardar(objeto, request.user, datos)
        except ValidationError as error:
            if hasattr(error, "error_dict"):
                for campo, errores in error.error_dict.items():
                    form.add_error(campo if campo in form.fields else None, errores)
            else:
                form.add_error(None, error.messages)
        else:
            messages.success(request, f"Se guardó «{objeto}».")
            return redirect("comercial:embudo")
    titulo = f"Editar «{objeto}»" if objeto else f"Nuevo {nombre}" if nombre in MASCULINOS else f"Nueva {nombre}"
    return render(request, plantilla, {"form": form, "titulo": titulo, "objeto": objeto},
                  status=422 if form.errors else 200)  # fmt: skip


@requiere("configuracion.ver", editar="configuracion.editar")
def etapa_form(request, pk=None):
    return _formulario(request, Etapa, EtapaForm, s.guardar_etapa, pk, "comercial/crm/embudo_form.html", "etapa")


@requiere("configuracion.ver", editar="configuracion.editar")
def resultado_form(request, pk=None):
    return _formulario(request, ResultadoSeguimiento, ResultadoForm, s.guardar_resultado, pk,
                       "comercial/crm/embudo_form.html", "resultado")  # fmt: skip


@requiere("configuracion.ver", editar="configuracion.editar")
def motivo_perdida_form(request, pk=None):
    return _formulario(request, MotivoPerdida, MotivoPerdidaForm, s.guardar_motivo_perdida, pk,
                       "comercial/crm/embudo_form.html", "motivo de pérdida")  # fmt: skip


@requiere("configuracion.ver", editar="configuracion.editar")
def proxima_accion_form(request, pk=None):
    return _formulario(request, ProximaAccion, ProximaAccionForm, s.guardar_proxima_accion, pk,
                       "comercial/crm/embudo_form.html", "próxima acción")  # fmt: skip


def _eliminar(request, objeto, eliminar):
    try:
        eliminar(objeto, request.user)
    except ValidationError as error:
        messages.error(request, " ".join(error.messages))
    else:
        messages.success(request, f"Se eliminó «{objeto}».")
    return redirect("comercial:embudo")


@require_POST
@requiere("configuracion.editar")
def etapa_eliminar(request, pk):
    return _eliminar(request, get_object_or_404(Etapa, pk=pk), s.eliminar_etapa)


@require_POST
@requiere("configuracion.editar")
def resultado_eliminar(request, pk):
    return _eliminar(request, get_object_or_404(ResultadoSeguimiento, pk=pk), s.eliminar_resultado)


@require_POST
@requiere("configuracion.editar")
def motivo_perdida_eliminar(request, pk):
    return _eliminar(request, get_object_or_404(MotivoPerdida, pk=pk), s.eliminar_motivo_perdida)


@require_POST
@requiere("configuracion.editar")
def proxima_accion_eliminar(request, pk):
    return _eliminar(request, get_object_or_404(ProximaAccion, pk=pk), s.eliminar_proxima_accion)
