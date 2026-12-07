"""Confirmaciones: la decisión de una persona sobre una llamada de agente que el alcance manda confirmar.

La crea el ejecutor (`compuertas`); aquí solo se decide. Decide una persona, por la pantalla del CRM: el usuario de la
llamada (si es persona) o quien administra todo (`permisos.es_admin`), que es quien decide por una cuenta de servicio.
Cualquier vía de agente, y cualquier cuenta de servicio, responde FueraDeAlcance: un agente no aprueba su propia
llamada. Igual que las aprobaciones de djangom.automatizaciones (esperas.py).
"""

from django.core.exceptions import ValidationError
from django.db import router, transaction
from django.utils import timezone

from djangom import contexto, permisos

from .errores import FueraDeAlcance, NoEncontrado
from .models import Confirmacion, CuentaDeServicio, EstadoConfirmacion


def visibles(persona):
    """Las confirmaciones de la persona; quien administra todo ve también las de los demás."""
    qs = Confirmacion.objects.select_related("usuario", "token", "decidida_por")
    return qs if permisos.es_admin(persona) else qs.filter(usuario=persona)


def _decidir(persona, confirmacion_id: int, estado: str, motivo: str) -> Confirmacion:
    if contexto.actual().es_agente or CuentaDeServicio.objects.filter(usuario=persona).exists():
        raise FueraDeAlcance(
            "Una confirmación la decide una persona en el CRM: ningún agente, integración ni automatización puede "
            "aprobarla o rechazarla."
        )
    confirmacion = visibles(persona).filter(pk=confirmacion_id).first()
    if confirmacion is None:
        raise NoEncontrado(f"No se encontró la confirmación {confirmacion_id}.")
    ahora = timezone.now()
    with transaction.atomic(using=router.db_for_write(Confirmacion)):
        tomada = Confirmacion.objects.filter(
            pk=confirmacion.pk, estado=EstadoConfirmacion.PENDIENTE, caduca_en__gt=ahora
        ).update(estado=estado, decidida_por=persona, decidida_en=ahora, motivo=motivo)
    confirmacion.refresh_from_db()
    if not tomada:
        if confirmacion.estado == EstadoConfirmacion.PENDIENTE:
            raise ValidationError("La confirmación ya caducó.")
        raise ValidationError(f"La confirmación ya está «{confirmacion.get_estado_display().lower()}».")
    return confirmacion


def aprobar(persona, confirmacion_id: int, motivo: str = "") -> Confirmacion:
    """El agente puede repetir la llamada con `confirmacion=<id>`: corre una sola vez, con los mismos datos."""
    return _decidir(persona, confirmacion_id, EstadoConfirmacion.APROBADA, (motivo or "").strip())


def rechazar(persona, confirmacion_id: int, motivo: str) -> Confirmacion:
    """El agente recibe el motivo si repite la llamada con esa confirmación."""
    if not (motivo or "").strip():
        raise ValidationError({"motivo": ["Rechazar lleva motivo."]})
    return _decidir(persona, confirmacion_id, EstadoConfirmacion.RECHAZADA, motivo.strip())
