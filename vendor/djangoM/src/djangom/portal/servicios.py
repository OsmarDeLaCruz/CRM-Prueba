"""Lo que hace el personal: invitar, revocar, marcar qué archivo se ve, revisar y atender. Desde vistas o agentes va por
`acciones.ejecutar` (portal/acciones.py). Lo que hace el cliente con su sesión está en cliente.py.

El correo sale en `on_commit`: si la transacción se revierte no llega una invitación a una cuenta que no existe.
"""

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from djangom.auditoria import Evento, registrar

from . import enlaces, sesion
from .bitacora import normalizar_correo
from .models import AdjuntoVisible, CuentaPortal, EstadoSolicitud, EstatusRevision, Motivo, RevisionDocumento, Solicitud

ORIGEN = "portal"


def _autor(usuario):
    return usuario if getattr(usuario, "is_authenticated", False) else None


def _correo_valido(correo: str) -> str:
    correo = normalizar_correo(correo)
    try:
        validate_email(correo)
    except ValidationError:
        raise ValidationError({"correo": "Escribe un correo válido."}) from None
    return correo


def _es_del_personal(correo: str) -> bool:
    """Una cuenta interna no se vuelve cuenta de portal: la misma persona con dos identidades confunde quién hizo qué."""
    Usuario = get_user_model()
    filtro = Q(**{f"{Usuario.USERNAME_FIELD}__iexact": correo})
    campo = Usuario.get_email_field_name()
    if campo:
        filtro |= Q(**{f"{campo}__iexact": correo})
    return Usuario.objects.filter(filtro).exists()


def _mandar_invitacion(cuenta) -> None:
    crudo = enlaces.emitir(cuenta, Motivo.INVITACION)
    transaction.on_commit(lambda: enlaces.enviar(cuenta, crudo, Motivo.INVITACION))


@transaction.atomic
def invitar(contacto, correo: str, usuario=None, *, nombre: str = "") -> CuentaPortal:
    """Crea la cuenta sin contraseña y le manda el enlace para ponerla. El personal nunca ve ni manda contraseñas."""
    correo = _correo_valido(correo)
    if not contacto.activo:
        raise ValidationError("Ese contacto está archivado.")
    if _es_del_personal(correo):
        raise ValidationError({"correo": "Ese correo es de una cuenta del personal, no de un cliente."})
    if CuentaPortal.objects.filter(correo=correo).exists():
        raise ValidationError({"correo": "Ese correo ya tiene cuenta en el portal."})
    try:
        with transaction.atomic():
            cuenta = CuentaPortal.objects.create(
                contacto=contacto, correo=correo, nombre=(nombre or "").strip()[:200], invitada_en=timezone.now(),
                invitada_por=_autor(usuario),
            )  # fmt: skip
    except IntegrityError:
        raise ValidationError({"correo": "Ese correo ya tiene cuenta en el portal."}) from None
    registrar(cuenta, _autor(usuario), Evento.CREADO, {"activa": [None, True]}, nota=f"Invitada para {contacto}.",
              origen=ORIGEN)  # fmt: skip
    _mandar_invitacion(cuenta)
    return cuenta


def _bloqueada(cuenta: CuentaPortal) -> CuentaPortal:
    return CuentaPortal.objects.select_for_update().get(pk=cuenta.pk)


@transaction.atomic
def reenviar_invitacion(cuenta: CuentaPortal, usuario=None) -> CuentaPortal:
    """Manda otro enlace; el anterior deja de servir. Quien ya puso contraseña la recupera desde el portal."""
    cuenta = _bloqueada(cuenta)
    if not cuenta.activa:
        raise ValidationError("La cuenta está revocada.")
    if not cuenta.pendiente:
        raise ValidationError("Esa persona ya puso su contraseña; si la olvidó, puede recuperarla desde el portal.")
    cuenta.invitada_en = timezone.now()
    cuenta.save(update_fields=["invitada_en"])
    registrar(cuenta, _autor(usuario), Evento.NOTA, nota="Se reenvió la invitación.", origen=ORIGEN)
    _mandar_invitacion(cuenta)
    return cuenta


@transaction.atomic
def revocar(cuenta: CuentaPortal, usuario=None, motivo: str = "") -> CuentaPortal:
    """Sus sesiones vivas y sus enlaces mueren aquí mismo, no al vencer."""
    cuenta = _bloqueada(cuenta)
    if not cuenta.activa:
        return cuenta
    cuenta.activa, cuenta.revocada_en, cuenta.revocada_por = False, timezone.now(), _autor(usuario)
    cuenta.save(update_fields=["activa", "revocada_en", "revocada_por"])
    sesion.cerrar_todas(cuenta)
    enlaces.anular(cuenta)
    registrar(cuenta, _autor(usuario), Evento.ESTADO, {"activa": [True, False]}, nota=motivo, estado="activa",
              origen=ORIGEN)  # fmt: skip
    return cuenta


@transaction.atomic
def reactivar(cuenta: CuentaPortal, usuario=None) -> CuentaPortal:
    """Vuelve a invitar a una cuenta revocada. Su contraseña vieja se borra: pudo ser la razón de revocarla."""
    cuenta = _bloqueada(cuenta)
    if cuenta.activa:
        raise ValidationError("La cuenta ya está activa.")
    cuenta.activa, cuenta.contrasena, cuenta.invitada_en = True, "", timezone.now()
    cuenta.revocada_en, cuenta.revocada_por = None, None
    cuenta.save(update_fields=["activa", "contrasena", "invitada_en", "revocada_en", "revocada_por"])
    registrar(cuenta, _autor(usuario), Evento.ESTADO, {"activa": [False, True]}, estado="activa", origen=ORIGEN)
    _mandar_invitacion(cuenta)
    return cuenta


@transaction.atomic
def marcar_visible(adjunto, usuario=None) -> AdjuntoVisible:
    visible, nuevo = AdjuntoVisible.objects.get_or_create(adjunto=adjunto, defaults={"marcado_por": _autor(usuario)})
    if nuevo:
        registrar(adjunto, _autor(usuario), Evento.NOTA, nota="Visible en el portal.", origen=ORIGEN)
    return visible


@transaction.atomic
def quitar_visible(adjunto, usuario=None) -> None:
    borradas, _ = AdjuntoVisible.objects.filter(adjunto=adjunto).delete()
    if borradas:
        registrar(adjunto, _autor(usuario), Evento.NOTA, nota="Dejó de ser visible en el portal.", origen=ORIGEN)


@transaction.atomic
def revisar_documento(revision: RevisionDocumento, usuario, estatus: str, motivo: str = "") -> RevisionDocumento:
    """Aprueba o rechaza; el rechazo lleva el motivo que verá el cliente."""
    if estatus not in (EstatusRevision.APROBADO, EstatusRevision.RECHAZADO):
        raise ValidationError({"estatus": "Elige aprobar o rechazar."})
    motivo = (motivo or "").strip()
    if estatus == EstatusRevision.RECHAZADO and not motivo:
        raise ValidationError({"motivo": "Escribe el motivo del rechazo: lo verá el cliente."})
    revision = RevisionDocumento.objects.select_for_update().get(pk=revision.pk)
    antes = revision.estatus
    revision.estatus, revision.motivo = estatus, motivo if estatus == EstatusRevision.RECHAZADO else ""
    revision.revisado_por, revision.revisado_en = _autor(usuario), timezone.now()
    revision.save()
    registrar(revision, _autor(usuario), Evento.ESTADO, {"estatus": [antes, estatus]}, estado="estatus", origen=ORIGEN)
    return revision


@transaction.atomic
def atender_solicitud(solicitud: Solicitud, usuario, estado: str, respuesta: str = "") -> Solicitud:
    """Cambia el estado; `respuesta` la ve el cliente. Rechazar lleva respuesta."""
    if estado not in EstadoSolicitud.values or estado == EstadoSolicitud.NUEVA:
        raise ValidationError({"estado": "Elige en proceso, atendida o rechazada."})
    respuesta = (respuesta or "").strip()
    if estado == EstadoSolicitud.RECHAZADA and not respuesta:
        raise ValidationError({"respuesta": "Escribe por qué se rechaza: lo verá el cliente."})
    solicitud = Solicitud.objects.select_for_update().get(pk=solicitud.pk)
    antes = solicitud.estado
    solicitud.estado, solicitud.respuesta = estado, respuesta or solicitud.respuesta
    solicitud.atendida_por, solicitud.atendida_en = _autor(usuario), timezone.now()
    solicitud.save()
    registrar(solicitud, _autor(usuario), Evento.ESTADO, {"estado": [antes, estado]}, estado="estado", origen=ORIGEN)
    return solicitud
