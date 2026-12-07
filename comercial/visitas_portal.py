"""Visitas que el cliente pide desde su portal y cómo el vendedor las convierte en oportunidad o levantamiento.

Aparte de servicios.py para no pasarlo de 1000 líneas; la visita es una SolicitudPortal de clase «visita» (por qué,
en el docstring del modelo).
"""

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone
from djangom.auditoria import Evento, cambios_entre, foto, registrar

from . import servicios
from .models import (
    ClaseSolicitudPortal,
    EstadoSolicitudPortal,
    PrioridadVisita,
    SolicitudPortal,
    TipoVisita,
)

DESTINOS = ("oportunidad", "levantamiento")


def solicitar_visita(usuario, *, tipo: str, prioridad: str, fecha_preferida=None, descripcion: str,
                     contacto_nombre: str = "", contacto_telefono: str = "", contacto_correo: str = "") -> SolicitudPortal:  # fmt: skip
    """Visita a nombre del cliente de la cuenta del portal. La programada exige fecha preferida de hoy en adelante;
    la urgente la ignora (el vendedor llama en cuanto la ve)."""
    cuenta = servicios.cuenta_de(usuario)
    if cuenta is None or not servicios.portal_activo(cuenta.cliente):
        raise ValidationError("Tu acceso al portal no está habilitado.")
    errores = {}
    if tipo not in TipoVisita.values:
        errores["tipo_visita"] = "Elige el tipo de visita."
    if prioridad not in PrioridadVisita.values:
        errores["prioridad"] = "Elige la prioridad."
    if prioridad == PrioridadVisita.PROGRAMADA:
        if fecha_preferida is None:
            errores["fecha_preferida"] = "Indica la fecha preferida."
        elif fecha_preferida < timezone.localdate():
            errores["fecha_preferida"] = "La fecha preferida no puede ser pasada."
    else:
        fecha_preferida = None
    descripcion = (descripcion or "").strip()[:2000]
    if not descripcion:
        errores["mensaje"] = "Describe qué necesitas."
    contacto_nombre, contacto_telefono, contacto_correo = (
        (contacto_nombre or "").strip(), (contacto_telefono or "").strip(), (contacto_correo or "").strip()
    )
    if not (contacto_telefono or contacto_correo):
        errores["contacto_telefono"] = "Deja un teléfono o un correo para contactarte."
    if errores:
        raise ValidationError(errores)
    with transaction.atomic():
        visita = SolicitudPortal(
            clase=ClaseSolicitudPortal.VISITA, cliente=cuenta.cliente, usuario=usuario, tipo_visita=tipo,
            prioridad=prioridad, fecha_preferida=fecha_preferida, mensaje=descripcion,
            contacto_nombre=contacto_nombre.strip()[:120], contacto_telefono=contacto_telefono.strip()[:40],
            contacto_correo=contacto_correo.strip()[:254],
        )  # fmt: skip
        visita.full_clean()
        visita.save()
        registrar(visita, usuario, Evento.CREADO, origen="portal")
    return visita


def _notas(visita) -> str:
    contacto = " · ".join(x for x in (visita.contacto_nombre, visita.contacto_telefono, visita.contacto_correo) if x)
    cuando = (f"programada, de preferencia el {visita.fecha_preferida:%d/%m/%Y}"
              if visita.prioridad == PrioridadVisita.PROGRAMADA else "urgente")  # fmt: skip
    return (f"Visita solicitada desde el portal ({visita.get_tipo_visita_display()}, {cuando}).\n"
            f"{visita.mensaje}\nContacto: {contacto or '—'}")  # fmt: skip


def atender_visita(visita, usuario, *, destino: str, razon_social):
    """Crea la oportunidad o el levantamiento de la visita, lo liga y la marca atendida. Uno de cada tipo por visita:
    un doble clic no duplica (la fila se bloquea y se revisa el enlace dentro de la transacción)."""
    if destino not in DESTINOS:
        raise ValidationError("Elige qué crear con la visita.")
    with transaction.atomic():
        visita = SolicitudPortal.objects.select_for_update(of=("self",)).select_related("cliente").get(pk=visita.pk)
        if not visita.es_visita:
            raise ValidationError("Solo una visita se convierte en oportunidad o levantamiento.")
        if getattr(visita, f"{destino}_id"):
            raise ValidationError(f"La visita ya tiene su {destino}.")
        if destino == "oportunidad":
            titulo = f"{visita.get_tipo_visita_display()} · {visita.cliente.nombre_comercial or visita.cliente.nombre}"
            creado = servicios.crear_oportunidad(usuario, razon_social=razon_social, datos={
                "titulo": titulo[:200], "contacto": visita.cliente, "notas": _notas(visita)})  # fmt: skip
        else:
            tipo = "nueva_aplicacion" if visita.tipo_visita == TipoVisita.PROYECTO else "otro"
            creado = servicios.crear_levantamiento(usuario, razon_social=razon_social, datos={
                "cliente": visita.cliente, "tipo_solicitud": tipo, "observaciones_tecnicas": _notas(visita)})  # fmt: skip
        antes = foto(visita, ["estado"])
        setattr(visita, destino, creado)
        visita.estado, visita.atendida_por = EstadoSolicitudPortal.ATENDIDA, usuario
        visita.save(update_fields=[destino, "estado", "atendida_por"])
        registrar(visita, usuario, Evento.ESTADO, cambios_entre(antes, visita, ["estado"]), estado="estado",
                  nota=f"Se creó {destino} {creado}")  # fmt: skip
    return creado


def visitas_por_atender(usuario):
    """Las visitas nuevas de los clientes de los que `usuario` es responsable: su aviso en la campana."""
    return SolicitudPortal.objects.filter(clase=ClaseSolicitudPortal.VISITA, estado=EstadoSolicitudPortal.NUEVA,
                                          cliente__responsable=usuario)  # fmt: skip
