"""Acciones de Meta: un agente maneja las cuentas y los eventos con los mismos permisos que una persona.

El token entra como `Secreto`, que la bitácora de `Ejecucion` enmascara en toda ruta (también si la entrada no validó) y
que la `Confirmacion` guarda como huella. Ninguna salida lleva el token ni el cifrado. El crudo de un evento lo escribió
un tercero: marca el contexto contaminado."""

from datetime import datetime
from typing import Literal

from django.core.exceptions import ImproperlyConfigured
from django.utils import timezone
from pydantic import Field

from djangom import contexto, permisos
from djangom.acciones import Efecto, Entrada, PaginaIn, PeriodoIn, Secreto, accion, paginar
from djangom.periodo import periodo_y_aviso

from . import alta as alta_wa
from . import graph, mantenimiento, servicios, tokens
from .apps import MODULO
from .models import AltaWhatsapp, CuentaMeta, EstadoEvento, EventoMeta

VER = f"{MODULO}.ver"
ADMINISTRAR = f"{MODULO}.administrar"
ERRORES = (graph.ErrorGraph, tokens.LlaveInvalida, ImproperlyConfigured)

SIN_ACCION: dict[str, str] = {
    "activa": "lee un ajuste",
    "exigir_activa": "regla interna de cada acción del alta",
    "problemas": "lee los ajustes; lo usan la pantalla y verificar_produccion",
    "emitir_estado": "es parte de pintar el botón: su salida es una credencial de un solo uso y no debe quedar en la bitácora",
}


def _momento(valor) -> str | None:
    return valor.isoformat() if valor is not None else None


def resumen_cuenta(c: CuentaMeta) -> dict:
    return {
        "id": c.pk, "clave": c.clave, "nombre": c.nombre, "tipo": c.tipo, "id_externo": c.id_externo,
        "estado": c.estado, "expira_en": _momento(c.expira_en), "renovacion": c.renovacion, "error": c.error,
        "renovada_en": _momento(c.renovada_en),
    }  # fmt: skip


def resumen_evento(e: EventoMeta) -> dict:
    return {
        "id": e.pk, "objeto": e.objeto, "estado": e.estado, "intentos": e.intentos, "error": e.error,
        "recibido_en": _momento(e.recibido_en), "enrutado_en": _momento(e.enrutado_en),
    }  # fmt: skip


class IdIn(Entrada):
    id: int


class CrearCuentaIn(Entrada):
    clave: str = Field(min_length=1, max_length=80, pattern=r"^[-a-zA-Z0-9_]+$",
                       description="El nombre que pone `Bandeja.credencial`.")  # fmt: skip
    nombre: str = Field(min_length=1, max_length=120)
    tipo: str = Field(min_length=1, max_length=20, description="whatsapp, instagram, messenger…")
    token: Secreto = Field(min_length=1, max_length=4096)
    id_externo: str = Field("", max_length=64)
    expira_en: datetime | None = None
    renovacion: str = Field(tokens.MANUAL, max_length=30)


class ReemplazarTokenIn(Entrada):
    id: int
    token: Secreto = Field(min_length=1, max_length=4096)
    expira_en: datetime | None = None


@accion("meta.cuentas", permiso=VER, efecto=Efecto.LEE, entrada=PaginaIn)
def cuentas(usuario, datos: PaginaIn):
    """Las cuentas de Meta, con su estado y cuándo vencen. El token no sale nunca."""
    filas, pagina = paginar(permisos.visibles(usuario, CuentaMeta), datos)
    return {**pagina, "cuentas": [resumen_cuenta(c) for c in filas]}


@accion("meta.crear_cuenta", permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, entrada=CrearCuentaIn,
        evento="meta.cuenta_creada", errores=ERRORES, servicio=servicios.crear_cuenta)  # fmt: skip
def crear_cuenta(usuario, datos: CrearCuentaIn):
    """Guarda un token cifrado. `clave` es lo que un canal nombra en su bandeja."""
    return resumen_cuenta(servicios.crear_cuenta(usuario, **datos.model_dump()))


@accion("meta.reemplazar_token", permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, entrada=ReemplazarTokenIn,
        modelo=CuentaMeta, evento="meta.token_reemplazado", errores=ERRORES,
        servicio=servicios.reemplazar_token)  # fmt: skip
def reemplazar_token(usuario, c: CuentaMeta, datos: ReemplazarTokenIn):
    """Pone un token nuevo y deja activa la cuenta, también si estaba por reautorizar."""
    return resumen_cuenta(servicios.reemplazar_token(usuario, c, datos.token, datos.expira_en))


@accion("meta.renovar_token", permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, entrada=IdIn, modelo=CuentaMeta,
        evento="meta.token_renovado", externa=True, errores=ERRORES, servicio=servicios.renovar_token)  # fmt: skip
def renovar_token(usuario, c: CuentaMeta, datos: IdIn):
    """Pide a Meta un token nuevo por la vía de la cuenta. Una cuenta «manual» se resuelve con `meta.reemplazar_token`."""
    return resumen_cuenta(servicios.renovar_token(usuario, c))


@accion("meta.verificar_token", permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, entrada=IdIn, modelo=CuentaMeta,
        evento="meta.token_verificado", externa=True, errores=ERRORES, servicio=servicios.verificar_token)  # fmt: skip
def verificar_token(usuario, c: CuentaMeta, datos: IdIn):
    """Le pregunta a Meta si el token sigue vivo, cuándo vence y qué permisos tiene."""
    hecho = servicios.verificar_token(usuario, c)
    return {**hecho, "expira_en": _momento(hecho["expira_en"])}


@accion("meta.eliminar_cuenta", permiso=ADMINISTRAR, efecto=Efecto.DESTRUCTIVA, entrada=IdIn, modelo=CuentaMeta,
        evento="meta.cuenta_eliminada", servicio=servicios.eliminar_cuenta)  # fmt: skip
def eliminar_cuenta(usuario, c: CuentaMeta, datos: IdIn):
    """Borra la cuenta y su token. Se niega si alguna bandeja la usa."""
    pk = c.pk
    servicios.eliminar_cuenta(usuario, c)
    return {"id": pk, "eliminada": True}


class EventosIn(PeriodoIn, PaginaIn):
    estado: Literal[tuple(EstadoEvento.values)] | None = None  # type: ignore[valid-type]
    objeto: str | None = Field(None, max_length=40)


@accion("meta.eventos", permiso=ADMINISTRAR, efecto=Efecto.LEE, entrada=EventosIn)
def eventos(usuario, datos: EventosIn):
    """Los webhooks recibidos, sin su contenido, filtrados por estado, `object` y periodo de recepción."""
    qs = permisos.visibles(usuario, EventoMeta).defer("crudo")
    if datos.estado:
        qs = qs.filter(estado=datos.estado)
    if datos.objeto:
        qs = qs.filter(objeto=datos.objeto)
    periodo, aviso = periodo_y_aviso(datos.parametros(), timezone.localdate(), defecto=None)
    if periodo is not None:
        qs = qs.filter(recibido_en__date__range=(periodo.desde, periodo.hasta))
    filas, pagina = paginar(qs, datos)
    if filas:
        contexto.contaminar()  # `error` puede citar lo que mandó el tercero
    return {**pagina, "aviso": aviso, "eventos": [resumen_evento(e) for e in filas]}


@accion("meta.evento", permiso=ADMINISTRAR, efecto=Efecto.LEE, entrada=IdIn, modelo=EventoMeta)
def evento(usuario, e: EventoMeta, datos: IdIn):
    """Un webhook con su contenido crudo, tal como llegó."""
    contexto.contaminar()
    return {**resumen_evento(e), "crudo": bytes(e.crudo).decode("utf-8", "replace"), "contaminado": True}


@accion("meta.reenrutar_evento", permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, entrada=IdIn, modelo=EventoMeta,
        evento="meta.evento_reenrutado", externa=True, servicio=servicios.reenrutar_evento)  # fmt: skip
def reenrutar_evento(usuario, e: EventoMeta, datos: IdIn):
    """Vuelve a enrutar un evento pendiente o sin destino. No duplica mensajes."""
    hecho = servicios.reenrutar_evento(usuario, e)
    return {"id": hecho.pk, "estado": hecho.estado}


@accion("meta.barrer", permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, evento="meta.barrido", externa=True)
def barrer(usuario, datos):
    """Corre ya lo periódico: tokens por vencer, eventos atascados, retención y lo de cada canal."""
    return mantenimiento.barrer()


ALTA_PERSONA = "El alta de WhatsApp la autoriza una persona en la ventana de Meta, con su sesión en el CRM."


def resumen_alta(a: AltaWhatsapp) -> dict:
    """Sin token ni PIN: ninguna salida los lleva, ni cifrados."""
    return {
        "id": a.pk, "phone_number_id": a.phone_number_id, "waba_id": a.waba_id, "nombre": a.nombre, "paso": a.paso,
        "error": a.error, "pasos": a.pasos(), "bandeja": a.bandeja_id, "cuenta": a.cuenta_id,
        "actualizada": _momento(a.actualizada),
    }  # fmt: skip


class RecibirAltaIn(Entrada):
    estado: Secreto = Field(min_length=1, max_length=2048, description="El estado firmado que pintó la pantalla.")
    sesion: Secreto = Field("", max_length=200, description="La llave de la sesión de quien abrió la pantalla.")
    code: Secreto = Field(min_length=1, max_length=4096, description="El código que devolvió Meta. Dura 30 segundos.")
    waba_id: str = Field(pattern=r"^\d{1,64}$")
    phone_number_id: str = Field(pattern=r"^\d{1,64}$")
    business_id: str = Field("", pattern=r"^\d{0,64}$")
    evento: str = Field("FINISH", max_length=60)
    pin: Secreto = Field("", pattern=r"^(\d{6})?$", description="El PIN del número, si ya tiene uno. Vacío: se genera.")


class ReanudarAltaIn(Entrada):
    id: int
    pin: Secreto = Field("", pattern=r"^(\d{6})?$", description="Para corregir el PIN de un número que ya tenía uno.")


@accion("meta.altas", permiso=ADMINISTRAR, efecto=Efecto.LEE, entrada=PaginaIn)
def altas(usuario, datos: PaginaIn):
    """Las altas de WhatsApp con un botón y el estado de cada paso."""
    alta_wa.exigir_activa()
    filas, pagina = paginar(permisos.visibles(usuario, AltaWhatsapp), datos)
    if any(a.error for a in filas):
        contexto.contaminar()  # `error` cita a Meta
    return {**pagina, "altas": [resumen_alta(a) for a in filas]}


@accion("meta.recibir_alta", permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, entrada=RecibirAltaIn,
        evento="meta.alta_recibida", externa=True, errores=ERRORES, servicio=alta_wa.recibir,
        solo_personas=ALTA_PERSONA)  # fmt: skip
def recibir_alta(usuario, datos: RecibirAltaIn):
    """Recibe lo que devolvió la ventana de Meta y corre los pasos al confirmar. La salida es el punto de partida: el
    resultado se lee en `meta.altas`."""
    return resumen_alta(alta_wa.recibir(usuario, **datos.model_dump()))


@accion("meta.reanudar_alta", permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, entrada=ReanudarAltaIn, modelo=AltaWhatsapp,
        evento="meta.alta_reanudada", externa=True, errores=ERRORES, servicio=alta_wa.reanudar,
        solo_personas=ALTA_PERSONA)  # fmt: skip
def reanudar_alta(usuario, a: AltaWhatsapp, datos: ReanudarAltaIn):
    """Retoma el alta en el paso que falta, sin repetir los hechos. El resultado se lee en `meta.altas`."""
    return resumen_alta(alta_wa.reanudar(usuario, a, datos.pin))


@accion("meta.descartar_alta", permiso=ADMINISTRAR, efecto=Efecto.DESTRUCTIVA, entrada=IdIn, modelo=AltaWhatsapp,
        evento="meta.alta_descartada", servicio=alta_wa.descartar, solo_personas=ALTA_PERSONA)  # fmt: skip
def descartar_alta(usuario, a: AltaWhatsapp, datos: IdIn):
    """Borra un alta sin terminar con su token y su PIN. Lo que ya hizo en Meta no se deshace."""
    pk = a.pk
    alta_wa.descartar(usuario, a)
    return {"id": pk, "descartada": True}
