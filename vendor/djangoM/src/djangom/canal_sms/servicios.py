"""Lo que se hace con SMS además de lo que ya hace la bandeja: bajas a mano, iniciar con el número normalizado y ver el
gasto del día. Toda función pública tiene su acción (`acciones.py`)."""

from django.core.exceptions import ValidationError
from django.db import transaction

from djangom.bandeja import servicios as bandeja
from djangom.bandeja.models import Bandeja, Conversacion, Mensaje
from djangom.texto import validar_telefono

from . import reglas
from .models import BajaSms

CANAL = "sms"


def _de_sms(b: Bandeja) -> Bandeja:
    if b.canal != CANAL:
        raise ValidationError({"id": "Esa bandeja no es de SMS."})
    return b


def dar_de_baja(usuario, b: Bandeja, telefono: str) -> BajaSms:
    """Deja de mandarle SMS a un número aunque no haya escrito STOP (lo pidió por otro medio)."""
    fila, _ = BajaSms.objects.get_or_create(
        bandeja=_de_sms(b), telefono=validar_telefono(telefono), defaults={"motivo": "manual"}
    )
    return fila


def reactivar(usuario, b: Bandeja, telefono: str) -> bool:
    """Quita la baja local. Si el número escribió STOP, Twilio sigue bloqueándolo hasta que escriba START: su rechazo
    (21610) lo vuelve a dar de baja. True si había baja."""
    borradas, _ = BajaSms.objects.filter(bandeja=_de_sms(b), telefono=validar_telefono(telefono)).delete()
    return bool(borradas)


def iniciar(usuario, b: Bandeja, telefono: str, texto: str, nombre: str = "") -> Mensaje:
    """Le escribe primero a un número. La identidad nace con el teléfono normalizado, para que su respuesta caiga en la
    misma conversación: `bandeja.iniciar` guardaría el número como se escribió."""
    digitos = validar_telefono(telefono)
    if reglas.esta_de_baja(_de_sms(b), digitos):
        raise ValidationError({"telefono": "Ese número pidió no recibir más SMS."})
    with transaction.atomic():
        return bandeja.iniciar(usuario, b, digitos, texto=texto, nombre=nombre)


def uso(usuario, c: Conversacion) -> dict:
    """Cuánto se ha mandado hoy en la conversación, el tope, si el número está de baja y si se puede escribir."""
    b = _de_sms(c.bandeja)
    de_baja = reglas.esta_de_baja(b, reglas.telefono_de(c.identidad.id_externo))
    enviados, tope = reglas.enviados_hoy(c), reglas.tope_de(b)
    return {
        "conversacion": c.pk, "enviados_hoy": enviados, "tope_diario": tope, "de_baja": de_baja,
        "puede_enviar": not de_baja and (tope is None or enviados < tope),
    }  # fmt: skip
