"""Base instalada del cliente: alta y edición de equipos que ya operan en su planta (EquipoInstalado).

La lista vive en la pestaña «Base instalada» de la ficha del cliente (catalogos.vistas_clientes). Ver: módulo de
clientes. Registrar o editar: «equipos» crear/editar, o poder editar ese cliente (vendedor asignado, Administración).
Desde un levantamiento con cliente se llega con ?levantamiento=<pk> y el equipo queda ligado a esa visita.
"""

from django.contrib import messages
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from djangom import permisos
from djangom.contactos.models import Contacto
from djangom.permisos import requiere
from djangom.web.vistas import id_entero

from nucleo.roles import puede_accion

from . import servicios_equipos
from .forms_base_instalada import EquipoInstaladoForm
from .models import EquipoInstalado


def puede_registrar(usuario, cliente, accion: str = "crear") -> bool:
    from catalogos.comun import puede_editar_cliente

    return puede_accion(usuario, "equipos", accion) or puede_editar_cliente(usuario, cliente)


def url_base(cliente) -> str:
    return reverse("catalogos:cliente_detalle", args=[cliente.pk]) + "?pestana=base"


def _levantamiento(request, cliente):
    """El levantamiento de ?levantamiento=, solo si es de este cliente y el usuario lo ve (Ventas, los suyos)."""
    pk = id_entero(request.GET.get("levantamiento") or request.POST.get("levantamiento") or "")
    if not pk or not permisos.puede(request.user, "levantamientos.ver"):
        return None
    from comercial.vistas_levantamientos import visibles

    return visibles(request.user).filter(pk=pk, cliente=cliente).first()


def _formulario(request, form, cliente, equipo=None, lev=None):
    volver = reverse("comercial:levantamiento_detalle", args=[lev.pk]) if lev else url_base(cliente)
    return render(request, "operacion/base_instalada/form.html", {
        "form": form, "cliente": cliente, "equipo": equipo, "levantamiento": lev, "volver": volver,
    }, status=422 if request.method == "POST" else 200)  # fmt: skip


@requiere("clientes.ver")
def nuevo(request, cliente_pk):
    cliente = get_object_or_404(Contacto, pk=cliente_pk, es_cliente=True)
    if not puede_registrar(request.user, cliente):
        return permisos.sin_permiso(request, "No puedes registrar equipos de este cliente.", modulo="clientes")
    lev = _levantamiento(request, cliente)
    form = EquipoInstaladoForm(request.POST or None, request.FILES or None)
    if request.method == "POST" and form.is_valid():
        equipo = servicios_equipos.guardar_equipo_instalado(request.user, form, cliente=cliente, levantamiento=lev)
        messages.success(request, f"Se registró «{equipo}» en la base instalada de {cliente.nombre}.")
        return redirect(reverse("comercial:levantamiento_detalle", args=[lev.pk]) if lev else url_base(cliente))
    return _formulario(request, form, cliente, lev=lev)


@requiere("clientes.ver")
def editar(request, pk):
    equipo = get_object_or_404(EquipoInstalado.objects.select_related("cliente"), pk=pk)
    if not puede_registrar(request.user, equipo.cliente, "editar"):
        return permisos.sin_permiso(request, "No puedes editar equipos de este cliente.", modulo="clientes")
    form = EquipoInstaladoForm(request.POST or None, request.FILES or None, instance=equipo)
    if request.method == "POST" and form.is_valid():
        servicios_equipos.guardar_equipo_instalado(request.user, form)
        messages.success(request, f"Se guardó «{equipo}».")
        return redirect(url_base(equipo.cliente))
    return _formulario(request, form, equipo.cliente, equipo)
