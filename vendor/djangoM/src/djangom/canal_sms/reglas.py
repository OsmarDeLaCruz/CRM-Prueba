"""Lo que decide si a un número se le puede mandar un SMS: la baja (STOP) y el tope por conversación y día. Una sola
fuente para `ventana` (no dejar escribir), `enviar` (la última barrera) y las acciones de lectura."""

import re
from datetime import datetime, time
from urllib.parse import urlsplit

from django.utils import timezone

from djangom.bandeja.models import Direccion, EstadoEntrega, Mensaje
from djangom.conf import ajuste
from djangom.texto import telefono_con_pais

from .models import BajaSms

# Las seis de Twilio más las que usa en Advanced Opt-Out: respetar de más es lo seguro.
PALABRAS_BAJA = {"STOP", "STOPALL", "UNSUBSCRIBE", "CANCEL", "END", "QUIT", "REVOKE", "OPTOUT"}
PALABRAS_ALTA = {"START", "YES", "UNSTOP"}
TOPE_POR_DEFECTO = 5


def palabra_clave(cuerpo: str) -> str:
    """«baja», «alta» o «»: el mensaje es solo la palabra, sin importar mayúsculas, espacios ni puntuación."""
    palabra = re.sub(r"[^\w]", "", (cuerpo or "").upper())
    if palabra in PALABRAS_BAJA:
        return "baja"
    return "alta" if palabra in PALABRAS_ALTA else ""


def telefono_de(texto: str) -> str:
    return telefono_con_pais(texto)


def esta_de_baja(bandeja, telefono: str) -> bool:
    return BajaSms.objects.filter(bandeja=bandeja, telefono=telefono).exists()


def tope_de(bandeja) -> int | None:
    """SMS por conversación y día; None, sin tope. La config de la bandeja gana al ajuste."""
    config = bandeja.config or {}
    valor = config["tope_diario"] if "tope_diario" in config else ajuste("CANAL_SMS_TOPE_DIARIO", TOPE_POR_DEFECTO)
    return None if valor is None else max(int(valor), 0)


def inicio_del_dia() -> datetime:
    return timezone.make_aware(datetime.combine(timezone.localdate(), time.min))


def enviados_hoy(conversacion, antes_de_pk: int | None = None) -> int:
    """Salientes de hoy (día local) que cuentan: los que no fallaron, en cola incluidos, porque saldrán y cobrarán.
    `antes_de_pk`: solo los anteriores a ese mensaje, para que un envío no lo bloqueen los que vienen detrás."""
    cuentan = Mensaje.objects.filter(
        conversacion=conversacion, direccion=Direccion.SALIENTE, creado__gte=inicio_del_dia()
    )
    if antes_de_pk is not None:
        cuentan = cuentan.filter(pk__lt=antes_de_pk)
    return cuentan.exclude(estado=EstadoEntrega.FALLIDO).count()


def tope_alcanzado(conversacion, antes_de_pk: int | None = None) -> bool:
    tope = tope_de(conversacion.bandeja)
    return tope is not None and enviados_hoy(conversacion, antes_de_pk) >= tope


def origen_publico(bandeja) -> str:
    """Esquema y host con que Twilio llama al CRM, de la config de la bandeja o del ajuste; vacío si no hay."""
    base = (bandeja.config or {}).get("url_publica") or ajuste("CANAL_SMS_URL_PUBLICA", "")
    partes = urlsplit(str(base))
    return f"{partes.scheme}://{partes.netloc}" if partes.scheme and partes.netloc else ""
