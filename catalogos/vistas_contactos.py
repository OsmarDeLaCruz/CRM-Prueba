"""Personas de contacto y direcciones de un cliente o proveedor, en diálogos del detalle.

Escriben por djangom.contactos.servicios; editar pide poder editar ese contacto (comun.puede_editar_contacto).
"""

from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404
from django.urls import reverse
from django.views.decorators.http import require_POST
from djangom.contactos import servicios as contactos
from djangom.contactos.forms import DireccionForm, PersonaForm
from djangom.contactos.models import Contacto, Direccion, PersonaDeContacto
from djangom.web.vistas import errores_de, responder

from .comun import errores_a_form, exigir, llenar, puede_editar_contacto, ve_contacto
from .forms import exigir_correo_y_telefono


def url_detalle(contacto, pestana: str = "") -> str:
    nombre = "catalogos:cliente_detalle" if contacto.es_cliente else "catalogos:proveedor_detalle"
    url = reverse(nombre, args=[contacto.pk])
    return f"{url}?pestana={pestana}" if pestana else url


def contexto_personas(contacto, puede: bool) -> dict:
    personas = [
        (p, llenar(reverse("catalogos:persona_editar", args=[p.pk]), "Editar persona de contacto", PersonaForm.prefijo,
                   {c: (p.telefono_legible if c == "telefono" else getattr(p, c)) for c in contactos.CAMPOS_PERSONA}))
        for p in contacto.personas.all()
    ]  # fmt: skip
    return {"personas": personas, "form_persona": PersonaForm() if puede else None,
            "llenar_persona_nueva": llenar(reverse("catalogos:persona_nueva", args=[contacto.pk]),
                                           "Nueva persona de contacto")}  # fmt: skip


def contexto_direcciones(contacto, puede: bool) -> dict:
    direcciones = [
        (d, llenar(reverse("catalogos:direccion_editar", args=[d.pk]), "Editar dirección", DireccionForm.prefijo,
                   {c: getattr(d, c) for c in contactos.CAMPOS_DIRECCION}))
        for d in contacto.direcciones.all()
    ]  # fmt: skip
    return {"direcciones": direcciones, "form_direccion": DireccionForm() if puede else None,
            "llenar_direccion_nueva": llenar(reverse("catalogos:direccion_nueva", args=[contacto.pk]),
                                             "Nueva dirección")}  # fmt: skip


def _contacto_editable(request, pk) -> Contacto:
    contacto = get_object_or_404(Contacto, pk=pk)
    exigir(ve_contacto(request.user, contacto) and puede_editar_contacto(request.user, contacto))
    return contacto


def _guardar(request, form, contacto, escribir, mensaje: str, pestana: str):
    destino = url_detalle(contacto, pestana)
    if form.is_valid():
        try:
            escribir(form.cleaned_data)
        except ValidationError as error:
            errores_a_form(form, error)
        else:
            return responder(request, destino, mensaje)
    return responder(request, destino, errores_de(form), ok=False, form=form)


def _datos(form, campos) -> dict:
    return {c: form.cleaned_data[c] for c in campos}


@require_POST
def persona_nueva(request, pk):
    contacto = _contacto_editable(request, pk)
    form = PersonaForm(request.POST, instance=PersonaDeContacto(contacto=contacto))
    exigir_correo_y_telefono(form)
    return _guardar(request, form, contacto,
                    lambda d: contactos.agregar_persona(contacto, request.user, _datos(form, contactos.CAMPOS_PERSONA)),
                    "Se agregó la persona de contacto.", "contactos")  # fmt: skip


@require_POST
def persona_editar(request, pk):
    persona = get_object_or_404(PersonaDeContacto.objects.select_related("contacto"), pk=pk)
    _contacto_editable(request, persona.contacto_id)
    form = PersonaForm(request.POST, instance=persona)
    return _guardar(request, form, persona.contacto,
                    lambda d: contactos.actualizar_persona(persona, request.user,
                                                           _datos(form, contactos.CAMPOS_PERSONA)),
                    "Se guardó la persona de contacto.", "contactos")  # fmt: skip


@require_POST
def persona_quitar(request, pk):
    persona = get_object_or_404(PersonaDeContacto.objects.select_related("contacto"), pk=pk)
    contacto = _contacto_editable(request, persona.contacto_id)
    try:
        contactos.quitar_persona(persona, request.user)
    except ValidationError as error:
        return responder(request, url_detalle(contacto, "contactos"), error.messages[0], ok=False)
    return responder(request, url_detalle(contacto, "contactos"), "Se quitó la persona de contacto.")


@require_POST
def direccion_nueva(request, pk):
    contacto = _contacto_editable(request, pk)
    form = DireccionForm(request.POST, instance=Direccion(contacto=contacto))
    return _guardar(request, form, contacto,
                    lambda d: contactos.agregar_direccion(contacto, request.user,
                                                          _datos(form, contactos.CAMPOS_DIRECCION)),
                    "Se agregó la dirección.", "direcciones")  # fmt: skip


@require_POST
def direccion_editar(request, pk):
    direccion = get_object_or_404(Direccion.objects.select_related("contacto"), pk=pk)
    _contacto_editable(request, direccion.contacto_id)
    form = DireccionForm(request.POST, instance=direccion)
    return _guardar(request, form, direccion.contacto,
                    lambda d: contactos.actualizar_direccion(direccion, request.user,
                                                             _datos(form, contactos.CAMPOS_DIRECCION)),
                    "Se guardó la dirección.", "direcciones")  # fmt: skip


@require_POST
def direccion_quitar(request, pk):
    direccion = get_object_or_404(Direccion.objects.select_related("contacto"), pk=pk)
    contacto = _contacto_editable(request, direccion.contacto_id)
    try:
        contactos.quitar_direccion(direccion, request.user)
    except ValidationError as error:
        return responder(request, url_detalle(contacto, "direcciones"), error.messages[0], ok=False)
    return responder(request, url_detalle(contacto, "direcciones"), "Se quitó la dirección.")
