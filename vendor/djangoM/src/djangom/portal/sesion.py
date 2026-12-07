"""La sesión del cliente: su propia cookie y su propia tabla. Nada aquí lee `request.user` ni `request.session`."""

import hashlib
import secrets
from datetime import timedelta

from django.utils import timezone

from djangom.conf import ajuste

from .models import SesionPortal

# Solo se reescribe `visto` cada tanto: una escritura por petición estorbaría sin ganar precisión.
REFRESCO = timedelta(minutes=5)


def segura() -> bool:
    return bool(ajuste("PORTAL_COOKIE_SEGURA", True))


def samesite() -> str:
    return ajuste("PORTAL_COOKIE_SAMESITE", "Strict")


def nombre_cookie() -> str:
    """Con `__Host-` el navegador exige Secure y Path=/ y no deja que un subdominio la plante."""
    nombre = ajuste("PORTAL_COOKIE", "dm_portal")
    return f"__Host-{nombre}" if segura() else nombre


def hash_de(valor: str) -> str:
    """SHA-256 sin sal: el valor ya trae 256 bits al azar; no hay diccionario que probar."""
    return hashlib.sha256(valor.encode()).hexdigest()


def _inactiva() -> timedelta:
    return timedelta(minutes=int(ajuste("PORTAL_SESION_INACTIVA_MIN", 120)))


def abrir(respuesta, cuenta) -> SesionPortal:
    """Abre una sesión con un valor nuevo, siempre generado aquí: un valor plantado por un tercero no sirve."""
    ahora = timezone.now()
    SesionPortal.objects.filter(cuenta=cuenta, vence__lte=ahora).delete()
    valor = secrets.token_urlsafe(32)
    horas = int(ajuste("PORTAL_SESION_HORAS", 12))
    fila = SesionPortal.objects.create(cuenta=cuenta, hash=hash_de(valor), vence=ahora + timedelta(hours=horas))
    respuesta.set_cookie(nombre_cookie(), valor, max_age=horas * 3600, path="/", secure=segura(), httponly=True,
                         samesite=samesite())  # fmt: skip
    return fila


def cuenta_de(request):
    """La cuenta de la cookie, o None si no hay, venció, se cerró o la cuenta ya no puede entrar."""
    valor = request.COOKIES.get(nombre_cookie())
    if not valor:
        return None
    ahora = timezone.now()
    fila = (
        SesionPortal.objects.select_related("cuenta__contacto")
        .filter(hash=hash_de(valor), vence__gt=ahora, visto__gt=ahora - _inactiva())
        .first()
    )
    if fila is None or not fila.cuenta.puede_entrar:
        return None
    if ahora - fila.visto > REFRESCO:
        SesionPortal.objects.filter(pk=fila.pk).update(visto=ahora)
    return fila.cuenta


def cerrar(request, respuesta) -> None:
    valor = request.COOKIES.get(nombre_cookie())
    if valor:
        SesionPortal.objects.filter(hash=hash_de(valor)).delete()
    olvidar(respuesta)


def olvidar(respuesta) -> None:
    respuesta.delete_cookie(nombre_cookie(), path="/", samesite=samesite())


def cerrar_todas(cuenta) -> None:
    SesionPortal.objects.filter(cuenta=cuenta).delete()
