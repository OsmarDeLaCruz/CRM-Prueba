"""Acciones del canal de Telegram: configurar el webhook, `ping` y el estado de los chats. El token y el secreto no entran
ni salen: viven en BANDEJA_CREDENCIALES. Mandar y leer mensajes son las acciones de `bandeja`."""

from typing import Literal

from pydantic import Field

from djangom import permisos
from djangom.acciones import Efecto, Entrada, PaginaIn, accion, paginar
from djangom.bandeja.apps import MODULO
from djangom.bandeja.models import Bandeja

from . import servicios
from .cliente import ErrorTelegram
from .models import EstadoChat, EstadoDeChat

VER = f"{MODULO}.ver"
ADMINISTRAR = f"{MODULO}.administrar"


class ConfigurarWebhookIn(Entrada):
    id: int
    url_base: str = Field("", max_length=300, description='URL https del CRM; sin ella, DJANGOM["TELEGRAM_URL_BASE"].')
    soltar_pendientes: bool = Field(False, description="Descarta lo que Telegram tenga sin entregar.")


class IdIn(Entrada):
    id: int


class ChatsIn(PaginaIn):
    bandeja_id: int | None = None
    estado: Literal["activo", "bloqueado", "desactivado"] | None = None
    chat_id: str | None = Field(None, max_length=64)


def resumen_chat(fila: EstadoDeChat) -> dict:
    return {
        "id": fila.pk, "bandeja": fila.bandeja_id, "chat_id": fila.chat_id, "estado": fila.estado,
        "se_le_puede_escribir": fila.estado == EstadoChat.ACTIVO, "desde": fila.desde.isoformat(), "motivo": fila.motivo,
    }  # fmt: skip


@accion("canal_telegram.configurar_webhook", permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, entrada=ConfigurarWebhookIn,
        modelo=Bandeja, evento="canal_telegram.webhook_configurado", externa=True, errores=(ErrorTelegram,),
        servicio=servicios.configurar_webhook)  # fmt: skip
def configurar_webhook(usuario, bandeja: Bandeja, datos: ConfigurarWebhookIn):
    """Llama a `setWebhook` con el secreto de las credenciales y las actualizaciones que el canal atiende."""
    return servicios.configurar_webhook(usuario, bandeja, url_base=datos.url_base, soltar_pendientes=datos.soltar_pendientes)


@accion("canal_telegram.ping", permiso=ADMINISTRAR, efecto=Efecto.LEE, entrada=IdIn, modelo=Bandeja, externa=True,
        servicio=servicios.ping)  # fmt: skip
def ping(usuario, bandeja: Bandeja, datos: IdIn):
    """Pregunta a `getMe` si el token sirve y qué bot es. Una falla es una respuesta, no un error."""
    salud = servicios.ping(bandeja)
    return {"ok": salud.ok, "detalle": salud.detalle}


@accion("canal_telegram.chats", permiso=VER, efecto=Efecto.LEE, entrada=ChatsIn)
def chats(usuario, datos: ChatsIn):
    """Los chats con un problema conocido o ya resuelto, de las bandejas que ve el usuario. Un chat sin fila está bien."""
    filas = permisos.visibles(usuario, EstadoDeChat).order_by("-desde", "-pk")
    if datos.bandeja_id is not None:
        filas = filas.filter(bandeja_id=datos.bandeja_id)
    if datos.estado is not None:
        filas = filas.filter(estado=datos.estado)
    if datos.chat_id is not None:
        filas = filas.filter(chat_id=datos.chat_id)
    pagina, resumen = paginar(filas, datos)
    return {**resumen, "chats": [resumen_chat(f) for f in pagina]}
