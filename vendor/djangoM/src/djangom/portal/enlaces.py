"""Enlaces de un solo uso y su correo. El token solo existe en claro dentro del correo: ninguna función lo devuelve a
una acción ni a una pantalla del personal.

shortcut: el token va en la ruta y queda en los logs de acceso del proxy; pesa poco porque es de un solo uso y caduca.
Si un cliente pide más, canjearlo por una cookie en el primer GET, como hace Django al restablecer contraseñas.
"""

import logging
import secrets
import threading
from datetime import timedelta

from django.core.exceptions import ImproperlyConfigured
from django.core.mail import send_mail
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone

from djangom.conf import ajuste

from .models import Motivo, TokenPortal
from .sesion import hash_de

log = logging.getLogger(__name__)


def horas(motivo: str) -> int:
    if motivo == Motivo.INVITACION:
        return int(ajuste("PORTAL_ENLACE_HORAS", 72))
    return int(ajuste("PORTAL_RECUPERAR_HORAS", 2))


def emitir(cuenta, motivo: str) -> str:
    """Un token nuevo; los anteriores de la cuenta dejan de servir."""
    anular(cuenta)
    crudo = secrets.token_urlsafe(32)
    TokenPortal.objects.create(
        cuenta=cuenta, hash=hash_de(crudo), motivo=motivo, vence=timezone.now() + timedelta(hours=horas(motivo))
    )
    return crudo


def anular(cuenta) -> None:
    TokenPortal.objects.filter(cuenta=cuenta, usado_en__isnull=True).update(usado_en=timezone.now())


def _vigentes(crudo: str):
    return TokenPortal.objects.filter(hash=hash_de(crudo), usado_en__isnull=True, vence__gt=timezone.now())


def vigente(crudo: str):
    """El token si sirve, sin gastarlo: un GET (un antivirus de correo que abre el enlace) no debe consumirlo."""
    return _vigentes(crudo).select_related("cuenta__contacto").first()


def vigente_con_candado(crudo: str):
    """Igual, con solo la fila del token tomada hasta el fin de la transacción."""
    return _vigentes(crudo).select_for_update(of=("self",)).select_related("cuenta__contacto").first()


def url_de(crudo: str) -> str:
    """De PORTAL_URL_BASE y nunca del encabezado Host: un Host falso mandaría el token al dominio del atacante."""
    base = ajuste("PORTAL_URL_BASE", "")
    if not base:
        raise ImproperlyConfigured('DJANGOM["PORTAL_URL_BASE"]: falta la URL pública del portal.')
    raiz = reverse("djangom_portal:inicio")
    ruta = reverse("djangom_portal:enlace", args=[crudo]).removeprefix(raiz)
    return f"{base.rstrip('/')}/{ruta}"


def _mandar(asunto: str, cuerpo: str, correo: str, cuenta_pk: int, motivo: str) -> bool:
    try:
        send_mail(asunto, cuerpo, None, [correo])
    except Exception:  # noqa: BLE001 - el correo no tumba la operación: queda en el log y el personal puede reenviar
        log.exception("No salió el correo de %s de la cuenta %s", motivo, cuenta_pk)
        return False
    return True


def enviar(cuenta, crudo: str, motivo: str, *, segundo_plano: bool = False) -> None:
    """`segundo_plano`: la recuperación responde sin esperar al servidor de correo; si no, el tiempo de respuesta diría
    qué correos tienen cuenta. Se arma antes de soltar el hilo porque el hilo no debe tocar la base."""
    marca = ajuste("PORTAL_MARCA", "")
    asunto = {
        Motivo.INVITACION: f"Tu acceso al portal {marca}".strip(),
        Motivo.RECUPERAR: f"Restablece tu contraseña del portal {marca}".strip(),
    }[motivo]
    cuerpo = render_to_string(
        f"djangom/portal/correo_{motivo}.txt", {"enlace": url_de(crudo), "horas": horas(motivo), "marca": marca}
    )
    argumentos = (asunto, cuerpo, cuenta.correo, cuenta.pk, motivo)
    if segundo_plano and ajuste("PORTAL_CORREO_SEGUNDO_PLANO", True):
        threading.Thread(target=_mandar, args=argumentos, daemon=True).start()
    else:
        _mandar(*argumentos)
