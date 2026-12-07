"""Ligar a un cliente una cuenta del portal que ya existe.

Frontera de seguridad: ligar solo crea la CuentaPortal, nunca toca el rol, la contraseña ni el estado de la cuenta, y
solo acepta una cuenta externa (rol «Cliente (portal)» y nada más) sin cliente. Lo no reconocible se rechaza: una cuenta
sin rol puede ser de un empleado al que se le quitó. Aparte de servicios.py para no pasarlo de 1000 líneas.
"""

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import Q
from djangom import permisos
from djangom.auditoria import Evento, registrar

from nucleo.roles import es_interno

from .models import CuentaPortal

ROL_EXTERNO = "cliente_portal"


def cuentas_con_correo(correo: str):
    """Las cuentas de ese correo: el usuario es el correo, pero una creada a mano puede traerlo solo en `email`."""
    correo = (correo or "").strip()
    if not correo:
        return get_user_model().objects.none()
    return get_user_model().objects.filter(Q(username__iexact=correo) | Q(email__iexact=correo))


def _es_interna(cuenta) -> bool:
    rol = permisos.rol_de_cuenta(cuenta)
    return cuenta.is_superuser or cuenta.is_staff or bool(rol and rol.clave != ROL_EXTERNO) or es_interno(cuenta)


def _rechazar(mensaje: str):
    raise ValidationError({"correo": mensaje})


def _revisar(cliente, cuentas: list):
    """La única cuenta de la lista si se puede ligar a `cliente`; si no, ValidationError con el motivo."""
    if len(cuentas) > 1:
        _rechazar("Hay más de una cuenta con ese correo: corrígelo en Usuarios antes de ligarla.")
    cuenta = cuentas[0]
    if _es_interna(cuenta):
        _rechazar("Esa es una cuenta interna de COEBSA: no se puede ligar a un cliente ni convertir en cuenta del portal.")
    if permisos.rol_de_cuenta(cuenta) is None:
        _rechazar("Esa cuenta no tiene el rol «Cliente (portal)»: no se puede ligar. Revísala en Usuarios.")
    enlace = CuentaPortal.objects.select_related("cliente").filter(usuario=cuenta).first()
    if enlace and enlace.cliente_id == cliente.pk:
        _rechazar("Esa cuenta ya está ligada a este cliente.")
    if enlace:
        _rechazar(f"Esa cuenta ya está ligada a otro cliente ({enlace.cliente.nombre}): no se puede ligar a este.")
    if not cuenta.is_active:
        _rechazar("Esa cuenta está desactivada: actívala en Usuarios antes de ligarla.")
    return cuenta


def cuenta_por_ligar(cliente, correo: str):
    """La cuenta que se puede ofrecer ligar; None si el correo está libre. ValidationError si existe y no se puede."""
    cuentas = list(cuentas_con_correo(correo)[:2])
    return _revisar(cliente, cuentas) if cuentas else None


def ligar_cuenta_portal(cliente, usuario, correo: str) -> CuentaPortal:
    """Revisa otra vez lo que se ofreció: entre la oferta y el clic la cuenta pudo cambiar, y el POST se puede armar."""
    with transaction.atomic():
        cuentas = list(cuentas_con_correo(correo).select_for_update()[:2])
        if not cuentas:
            _rechazar("No hay ninguna cuenta con ese correo.")
        cuenta = _revisar(cliente, cuentas)
        try:
            with transaction.atomic():
                enlace = CuentaPortal.objects.create(usuario=cuenta, cliente=cliente)
        except IntegrityError:
            _rechazar("Esa cuenta se acaba de ligar a un cliente: revisa la lista.")
        registrar(cliente, usuario, Evento.NOTA, nota=f"Cuenta del portal {cuenta.username} ligada")
    return enlace
