"""La bitácora `Acceso` y el límite de tasa que se cuenta sobre ella, en la base para que valga entre procesos.

shortcut: contar y luego escribir deja pasar unos intentos de más en paralelo; basta porque cada intento paga el hash de
la contraseña. Si el portal recibe ataques sostenidos, mover el contador a un incremento atómico.
"""

from datetime import timedelta

from django.utils import timezone
from django.utils.crypto import salted_hmac

from djangom.conf import ajuste
from djangom.web.seguridad import ip_cliente

from .models import Acceso

SAL = "djangom.portal.correo"


def normalizar_correo(correo: str) -> str:
    return (correo or "").strip().lower()


def hash_de_correo(correo: str) -> str:
    return salted_hmac(SAL, normalizar_correo(correo), algorithm="sha256").hexdigest()


def anotar(request, evento: str, *, correo: str = "", cuenta=None, detalle: str = "") -> Acceso:
    return Acceso.objects.create(
        cuenta=cuenta, evento=evento, correo_hash=hash_de_correo(correo) if correo else "",
        ip=ip_cliente(request)[:45], detalle=detalle[:200],
    )  # fmt: skip


def _desde():
    return timezone.now() - timedelta(minutes=int(ajuste("PORTAL_TASA_VENTANA_MIN", 15)))


def excedida(request, eventos, *, correo: str = "", por_correo: int = 0, por_ip: int = 0) -> bool:
    """¿Se pasó del límite en la ventana? Por hash del correo, exista o no: bloquear solo los que existen los delataría."""
    recientes = Acceso.objects.filter(evento__in=eventos, momento__gte=_desde())
    if correo and por_correo and recientes.filter(correo_hash=hash_de_correo(correo)).count() >= por_correo:
        return True
    ip = ip_cliente(request)[:45]
    return bool(por_ip and recientes.filter(ip=ip).count() >= por_ip)


def escrituras_excedidas(cuenta, evento: str) -> bool:
    """Tope por cuenta de subidas y solicitudes: una cuenta robada no llena el storage ni la bandeja."""
    desde = timezone.now() - timedelta(hours=1)
    tope = int(ajuste("PORTAL_ESCRITURAS_POR_HORA", 30))
    return Acceso.objects.filter(cuenta=cuenta, evento=evento, momento__gte=desde).count() >= tope
