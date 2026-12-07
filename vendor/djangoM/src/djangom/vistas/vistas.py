"""Guardar, editar y borrar una vista: solo POST, con sesión y CSRF, y de vuelta a la lista (`next`, local).

No pasan por djangom.acciones ni por la auditoría: una vista guardada es una preferencia de la pantalla, no una
operación del negocio que un agente deba poder hacer ni que tenga que quedar en la bitácora.
"""

from urllib.parse import urlsplit

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import IntegrityError, transaction
from django.http import Http404
from django.shortcuts import get_object_or_404, redirect
from django.urls import NoReverseMatch, reverse
from django.views.decorators.http import require_POST

from djangom.conf import ajuste
from djangom.web.vistas import es_segura

from .models import VistaGuardada
from .registro import lista_de, normalizar, puede_ver

NOMBRE_MAX = VistaGuardada._meta.get_field("nombre").max_length


def _regreso(request, ruta: str) -> str:
    destino = request.POST.get("next", "")
    if es_segura(request, destino):
        return destino
    try:
        return reverse(ruta)
    except NoReverseMatch:
        return "/"


def _nombre(request) -> str:
    return " ".join(request.POST.get("nombre", "").split())[:NOMBRE_MAX]


def _repetido(request, ruta: str, nombre: str, excepto=None) -> bool:
    otras = VistaGuardada.objects.filter(usuario=request.user, ruta=ruta, nombre__iexact=nombre)
    return otras.exclude(pk=getattr(excepto, "pk", None)).exists()


def _error(request, texto: str, regreso: str):
    messages.error(request, texto, fail_silently=True)
    return redirect(regreso)


@login_required
@require_POST
def guardar(request):
    ruta = request.POST.get("ruta", "")
    lista = lista_de(ruta)
    if lista is None or not puede_ver(request.user, lista):
        raise Http404("Lista sin vistas")
    regreso = _regreso(request, ruta)
    nombre = _nombre(request)
    consulta = normalizar(request.POST.get("consulta", ""), lista.ignorar)
    if not nombre:
        return _error(request, "La vista necesita un nombre.", regreso)
    if not consulta:
        return _error(request, "Filtra la lista antes de guardar la vista.", regreso)
    with transaction.atomic():
        propias = VistaGuardada.objects.select_for_update().filter(usuario=request.user, ruta=ruta)
        if len(propias) >= ajuste("VISTAS_MAXIMO", 50):
            return _error(request, "Llegaste al máximo de vistas de esta lista; borra alguna.", regreso)
        if _repetido(request, ruta, nombre):
            return _error(request, f"Ya tienes una vista «{nombre}».", regreso)
        # Del queryset ya bloqueado: un aggregate sobre select_for_update es «SELECT MAX … FOR UPDATE», que Postgres rechaza.
        orden = max((v.orden for v in propias), default=0) + 1
        try:
            with transaction.atomic():
                VistaGuardada.objects.create(
                    usuario=request.user,
                    ruta=ruta,
                    nombre=nombre,
                    consulta=consulta,
                    compartida=bool(request.POST.get("compartida")),
                    orden=orden,
                )
        except IntegrityError:
            # Dos guardados a la vez con el mismo nombre: gana uno, el otro ve el mismo aviso que si ya existiera.
            return _error(request, f"Ya tienes una vista «{nombre}».", regreso)
    messages.success(request, f"Vista «{nombre}» guardada.", fail_silently=True)
    return redirect(f"{urlsplit(regreso).path}?{consulta}")


def _propia(request, pk: int) -> VistaGuardada:
    """Solo el dueño: la de otro, aunque esté compartida, responde 404."""
    vista = get_object_or_404(VistaGuardada, pk=pk, usuario=request.user)
    lista = lista_de(vista.ruta)
    if lista is not None and not puede_ver(request.user, lista):
        raise Http404("Lista sin vistas")
    return vista


@login_required
@require_POST
def editar(request, pk: int):
    vista = _propia(request, pk)
    regreso = _regreso(request, vista.ruta)
    nombre = _nombre(request)
    if not nombre:
        return _error(request, "La vista necesita un nombre.", regreso)
    if _repetido(request, vista.ruta, nombre, excepto=vista):
        return _error(request, f"Ya tienes una vista «{nombre}».", regreso)
    vista.nombre = nombre
    vista.compartida = bool(request.POST.get("compartida"))
    vista.save(update_fields=["nombre", "compartida"])
    messages.success(request, "Vista actualizada.", fail_silently=True)
    return redirect(regreso)


@login_required
@require_POST
def borrar(request, pk: int):
    vista = _propia(request, pk)
    regreso = _regreso(request, vista.ruta)
    nombre = vista.nombre
    vista.delete()
    messages.success(request, f"Vista «{nombre}» borrada.", fail_silently=True)
    return redirect(urlsplit(regreso).path)
