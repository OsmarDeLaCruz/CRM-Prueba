"""Acciones del propio djangom.acciones (fase 2): tokens de agente y confirmaciones. Módulo de permisos «agentes».

- `acciones.tokens` (lee, `agentes.ver`): los tokens propios; quien administra todo ve los de todos.
- `acciones.crear_token` y `acciones.revocar_token` (configuracion, `agentes.editar`): una persona crea tokens para sí
  misma; quien administra todo, también para una cuenta de servicio. Ninguna vía de agente crea tokens. El valor en
  claro no queda en la bitácora: va solo en `Hecho.valor.valor_en_claro`, para la pantalla que lo muestra una vez.
- `acciones.confirmaciones` (lee, `agentes.ver`), `acciones.aprobar_confirmacion` y `acciones.rechazar_confirmacion`
  (escribe, `agentes.editar`): solo una persona, por la pantalla del CRM (ver `confirmaciones`).

Crear, revocar, aprobar y rechazar llevan `solo_personas`: ninguna vía de agente las ve ni las ejecuta. Los servicios
repiten la regla para quien los llame directo (un script, una automatización que no pase por el ejecutor).
"""

from typing import Literal

from django.utils import timezone
from pydantic import Field

from djangom import permisos

from . import confirmaciones, tokens
from .apps import MODULO
from .errores import NoEncontrado, SinPermiso
from .models import Confirmacion, CuentaDeServicio, EstadoConfirmacion, Token, ViaDeToken
from .registro import Efecto, Entrada, accion

VER = f"{MODULO}.ver"
EDITAR = f"{MODULO}.editar"
CREAR_PERSONA = "Ningún agente crea tokens: los crea una persona en el CRM."
REVOCAR_PERSONA = "Ningún agente revoca tokens: los revoca una persona en el CRM."
CONFIRMACIONES_PERSONA = (
    "Una confirmación la decide una persona en el CRM: ningún agente, integración ni automatización puede aprobarla "
    "o rechazarla."
)

SIN_ACCION = {
    "autenticar": "la llama cada transporte (REST, CLI, MCP) antes de ejecutar: no es una operación del CRM",
    "usar_token": "arma el contexto de una llamada; no cambia nada",
    "huella": "auxiliar de crear_token y autenticar",
    "dias_max": "lee un ajuste",
    "visibles": "consulta interna de las acciones de confirmaciones",
}


def _momento(valor) -> str | None:
    return valor.isoformat() if valor is not None else None


def _persona(usuario) -> dict:
    return {"id": usuario.pk, "nombre": usuario.get_username()}


def resumen_token(token: Token) -> dict:
    return {
        "id": token.pk,
        "nombre": token.nombre,
        "prefijo": token.prefijo,
        "usuario": _persona(token.usuario),
        "via": token.via,
        "alcance": token.alcance,
        "caduca_en": _momento(token.caduca_en),
        "revocado_en": _momento(token.revocado_en),
        "ultimo_uso": _momento(token.ultimo_uso),
        "vigente": token.vigente,
        "creado": _momento(token.creado),
    }


def resumen_confirmacion(c: Confirmacion) -> dict:
    return {
        "id": c.pk,
        "accion": c.accion,
        "version": c.version,
        "datos": c.datos,
        "usuario": _persona(c.usuario),
        "via": c.via,
        "token": None if c.token is None else {"id": c.token.pk, "nombre": c.token.nombre, "prefijo": c.token.prefijo},
        "contaminado": c.contaminado,
        "resumen": c.resumen,
        "simulada": c.simulada,
        "estado": c.estado if c.estado != EstadoConfirmacion.PENDIENTE or c.caduca_en > timezone.now() else "caducada",
        "caduca_en": _momento(c.caduca_en),
        "decidida_por": None if c.decidida_por is None else _persona(c.decidida_por),
        "decidida_en": _momento(c.decidida_en),
        "motivo": c.motivo,
        "ejecucion": c.ejecucion_id,
        "creada": _momento(c.creada),
    }


class TokensIn(Entrada):
    inactivos: bool = False
    limite: int = Field(default=100, ge=1, le=500)


def _tokens_visibles(usuario):
    qs = Token.objects.select_related("usuario")
    return qs if permisos.es_admin(usuario) else qs.filter(usuario=usuario)


@accion("acciones.tokens", permiso=VER, efecto=Efecto.LEE, entrada=TokensIn)
def listar_tokens(usuario, datos: TokensIn):
    """Los tokens de agente propios (quien administra todo ve todos), del más nuevo al más viejo. Sin `inactivos`,
    solo los vigentes. Nunca trae el valor: solo su prefijo."""
    qs = _tokens_visibles(usuario)
    if not datos.inactivos:
        qs = qs.filter(revocado_en__isnull=True, caduca_en__gt=timezone.now())
    total = qs.count()
    filas = list(qs[: datos.limite])
    return {"total": total, "ocultos": max(total - len(filas), 0), "tokens": [resumen_token(t) for t in filas]}


class CrearTokenIn(Entrada):
    nombre: str = Field(min_length=1, max_length=100)
    via: Literal["rest", "cli", "mcp"] = ViaDeToken.REST.value
    caduca_dias: int = Field(ge=1)
    alcance: dict | None = None
    usuario_id: int | None = None  # solo quien administra todo, y solo para una cuenta de servicio


@accion("acciones.crear_token", permiso=EDITAR, efecto=Efecto.CONFIGURACION, entrada=CrearTokenIn,
        evento="acciones.token_creado", servicio=tokens.crear_token, solo_personas=CREAR_PERSONA)  # fmt: skip
def crear_token(usuario, datos: CrearTokenIn):
    """Crea un token de agente con caducidad y, si se da, su alcance propio (el formato de ACCIONES_AGENTES; se
    intersecta con el global). El valor se muestra una sola vez. Ningún agente crea tokens."""
    dueno = usuario
    if datos.usuario_id is not None and datos.usuario_id != usuario.pk:
        if not permisos.es_admin(usuario):
            raise SinPermiso("Solo quien administra todo crea tokens para una cuenta de servicio.")
        cuenta = CuentaDeServicio.objects.select_related("usuario").filter(usuario_id=datos.usuario_id).first()
        if cuenta is None:
            raise NoEncontrado(f"No se encontró la cuenta de servicio {datos.usuario_id}.")
        dueno = cuenta.usuario
    token, valor = tokens.crear_token(
        dueno, datos.nombre, via=datos.via, caduca_dias=datos.caduca_dias, alcance=datos.alcance, creado_por=usuario
    )
    token.valor_en_claro = valor  # fuera de a_json: la salida guardada solo lleva {modelo, id, texto}
    return token


class TokenIdIn(Entrada):
    id: int


@accion("acciones.revocar_token", permiso=EDITAR, efecto=Efecto.CONFIGURACION, entrada=TokenIdIn,
        evento="acciones.token_revocado", servicio=tokens.revocar, solo_personas=REVOCAR_PERSONA)  # fmt: skip
def revocar_token(usuario, datos: TokenIdIn):
    """Revoca un token propio (quien administra todo, cualquiera). Es para siempre."""
    token = _tokens_visibles(usuario).filter(pk=datos.id).first()
    if token is None:
        raise NoEncontrado(f"No se encontró el token {datos.id}.")
    return resumen_token(tokens.revocar(token, usuario))


class ConfirmacionesIn(Entrada):
    estado: Literal["pendiente", "todas"] = "pendiente"
    limite: int = Field(default=100, ge=1, le=500)


@accion("acciones.confirmaciones", permiso=VER, efecto=Efecto.LEE, entrada=ConfirmacionesIn)
def listar_confirmaciones(usuario, datos: ConfirmacionesIn):
    """Las confirmaciones de las llamadas propias (quien administra todo ve todas), de la más nueva a la más vieja;
    por defecto, solo las pendientes que no han caducado."""
    qs = confirmaciones.visibles(usuario)
    if datos.estado == "pendiente":
        qs = qs.filter(estado=EstadoConfirmacion.PENDIENTE, caduca_en__gt=timezone.now())
    total = qs.count()
    filas = list(qs[: datos.limite])
    return {
        "total": total,
        "ocultas": max(total - len(filas), 0),
        "confirmaciones": [resumen_confirmacion(c) for c in filas],
    }


class AprobarIn(Entrada):
    id: int
    motivo: str = Field(default="", max_length=1000)


class RechazarIn(Entrada):
    id: int
    motivo: str = Field(min_length=1, max_length=1000)


@accion("acciones.aprobar_confirmacion", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=AprobarIn,
        evento="acciones.confirmacion_aprobada", servicio=confirmaciones.aprobar,
        solo_personas=CONFIRMACIONES_PERSONA)  # fmt: skip
def aprobar_confirmacion(usuario, datos: AprobarIn):
    """Aprueba una confirmación pendiente: el agente puede repetir la llamada una vez. Solo una persona, en el CRM."""
    return resumen_confirmacion(confirmaciones.aprobar(usuario, datos.id, datos.motivo))


@accion("acciones.rechazar_confirmacion", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=RechazarIn,
        evento="acciones.confirmacion_rechazada", servicio=confirmaciones.rechazar,
        solo_personas=CONFIRMACIONES_PERSONA)  # fmt: skip
def rechazar_confirmacion(usuario, datos: RechazarIn):
    """Rechaza una confirmación pendiente, con motivo. Solo una persona, en el CRM."""
    return resumen_confirmacion(confirmaciones.rechazar(usuario, datos.id, datos.motivo))
