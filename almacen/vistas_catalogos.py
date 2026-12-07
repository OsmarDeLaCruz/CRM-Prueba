"""Catálogos internos de almacén: marcas y ubicaciones. Altas y cambios por almacen.servicios; nada se borra."""

from django.core.exceptions import ValidationError
from django.db.models import Count
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from djangom.permisos import requiere
from djangom.web.vistas import errores_de, responder

from . import servicios
from .forms_inventario import MarcaForm, UbicacionForm
from .models import Marca, Ubicacion
from .vistas_comun import almacen_activo, permisos_de

CATALOGOS = {
    "marcas": (Marca, MarcaForm, servicios.guardar_marca, "Marcas", "marca"),
    "ubicaciones": (Ubicacion, UbicacionForm, servicios.guardar_ubicacion, "Ubicaciones", "ubicación"),
}


def _lista(cual, almacen=None):
    modelo = CATALOGOS[cual][0]
    qs = modelo.objects.annotate(n_productos=Count("productos"))
    if modelo is not Ubicacion:
        return qs
    qs = qs.select_related("almacen")
    return qs.filter(almacen=almacen) if almacen is not None else qs


def _inicial(objeto) -> dict:
    if isinstance(objeto, Marca):
        return {"nombre": objeto.nombre, "activa": objeto.activa}
    return {"almacen": objeto.almacen_id, "clave": objeto.clave, "descripcion": objeto.descripcion,
            "activa": objeto.activa}  # fmt: skip


def _vista(request, cual, pk=None):
    modelo, Form, guardar, titulo, nombre = CATALOGOS[cual]
    # Las ubicaciones son de un almacén: con empresa activa, solo las del suyo.
    almacen = almacen_activo(request) if modelo is Ubicacion else None
    objeto = get_object_or_404(_lista(cual, almacen), pk=pk) if pk else None
    plantilla = "almacen/catalogos/catalogo.html"
    extra = {"almacen": almacen} if modelo is Ubicacion else {}
    form = Form(request.POST or None, initial=_inicial(objeto) if objeto else None, **extra)
    contexto = {"cual": cual, "titulo": titulo, "nombre": nombre, "objeto": objeto, "filas": _lista(cual, almacen),
                "puede": permisos_de(request)}  # fmt: skip
    if request.method != "POST":
        return render(request, plantilla, {"form": form, **contexto})
    if form.is_valid():
        try:
            guardado = guardar(form.cleaned_data, request.user, objeto)
        except ValidationError as error:
            if hasattr(error, "error_dict"):
                for campo, errores in error.error_dict.items():
                    form.add_error(campo if campo in form.fields else None, errores)
            else:
                form.add_error(None, error)
        else:
            return responder(request, reverse(f"almacen:{cual}"), f"Se guardó «{guardado}».")
    return responder(request, reverse(f"almacen:{cual}"), errores_de(form), ok=False, form=form, plantilla=plantilla,
                     contexto=contexto)  # fmt: skip


@requiere("inventario.ver", editar="inventario.editar")
def marcas(request, pk=None):
    return _vista(request, "marcas", pk)


@requiere("inventario.ver", editar="inventario.editar")
def ubicaciones(request, pk=None):
    return _vista(request, "ubicaciones", pk)
