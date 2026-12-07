"""Acciones del canal SMS. La configuración de la bandeja (número, tope diario, URL pública) va por
`bandeja.crear_bandeja` y `bandeja.editar_bandeja`: aquí solo lo propio del canal. Lo escrito por el tercero no sale
de estas lecturas: los mensajes los lee `bandeja.conversacion`, que los marca contaminados."""

from django.core.exceptions import ValidationError
from pydantic import Field

from djangom import permisos
from djangom.acciones import Efecto, Entrada, PaginaIn, accion, paginar
from djangom.bandeja.acciones import ADMINISTRAR, EDITAR, VER, IdIn, _saliente
from djangom.bandeja.models import Bandeja, Conversacion

from . import segmentos, servicios
from .models import BajaSms

SIN_ACCION: dict[str, str] = {}


def resumen_baja(b: BajaSms) -> dict:
    return {
        "id": b.pk,
        "bandeja": b.bandeja_id,
        "telefono": b.telefono,
        "motivo": b.motivo,
        "desde": b.desde.isoformat(),
    }


class BajasIn(PaginaIn):
    bandeja_id: int | None = None


class NumeroIn(Entrada):
    id: int = Field(description="La bandeja de SMS.")
    telefono: str = Field(min_length=1, max_length=30)


class IniciarSmsIn(NumeroIn):
    texto: str = Field(min_length=1, max_length=1600)
    nombre: str = Field("", max_length=200)


class EstimarIn(Entrada):
    texto: str = Field(max_length=5000)


@accion("canal_sms.bajas", permiso=VER, efecto=Efecto.LEE, entrada=BajasIn)
def bajas(usuario, datos: BajasIn):
    """Los números que no reciben SMS (STOP o baja a mano), de las bandejas que ve el usuario."""
    filas = permisos.visibles(usuario, BajaSms)
    if datos.bandeja_id is not None:
        filas = filas.filter(bandeja_id=datos.bandeja_id)
    pagina, resumen = paginar(filas, datos)
    return {**resumen, "bajas": [resumen_baja(b) for b in pagina]}


@accion("canal_sms.dar_de_baja", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=NumeroIn, modelo=Bandeja,
        evento="canal_sms.baja_registrada", servicio=servicios.dar_de_baja)  # fmt: skip
def dar_de_baja(usuario, b: Bandeja, datos: NumeroIn):
    """No volver a mandarle SMS a un número desde esta bandeja."""
    return resumen_baja(servicios.dar_de_baja(usuario, b, datos.telefono))


@accion("canal_sms.reactivar", permiso=ADMINISTRAR, efecto=Efecto.ESCRIBE, entrada=NumeroIn, modelo=Bandeja,
        evento="canal_sms.baja_quitada", servicio=servicios.reactivar)  # fmt: skip
def reactivar(usuario, b: Bandeja, datos: NumeroIn):
    """Quita la baja local de un número. Si escribió STOP, Twilio lo seguirá rechazando hasta que escriba START."""
    return {"quitada": servicios.reactivar(usuario, b, datos.telefono)}


@accion("canal_sms.iniciar", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=IniciarSmsIn, modelo=Bandeja,
        evento="canal_sms.iniciada", externa=True, servicio=servicios.iniciar)  # fmt: skip
def iniciar(usuario, b: Bandeja, datos: IniciarSmsIn):
    """Le escribe primero a un número (cada SMS cuesta). Normaliza el teléfono: úsala en vez de `bandeja.iniciar`."""
    if not datos.texto.strip():
        raise ValidationError({"texto": "Escribe un mensaje."})
    return _saliente(servicios.iniciar(usuario, b, datos.telefono, datos.texto, datos.nombre))


@accion("canal_sms.uso", permiso=VER, efecto=Efecto.LEE, entrada=IdIn, modelo=Conversacion, servicio=servicios.uso)
def uso(usuario, c: Conversacion, datos: IdIn):
    """SMS mandados hoy en la conversación, su tope diario y si se le puede escribir."""
    return servicios.uso(usuario, c)


@accion("canal_sms.estimar", permiso=VER, efecto=Efecto.LEE, entrada=EstimarIn)
def estimar(usuario, datos: EstimarIn):
    """Cuántos segmentos (y cobros) tendría un texto: GSM-7 160/153 por parte; con acentos fuera de GSM o emoji, 70/67."""
    return segmentos.contar(datos.texto)
