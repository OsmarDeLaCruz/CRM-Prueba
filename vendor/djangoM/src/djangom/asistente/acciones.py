"""Acciones del asistente (fase 2). Módulo de permisos «asistente»; cada quien solo ve y toca sus conversaciones.

- `asistente.conversaciones` y `asistente.conversacion` (lee, `asistente.ver`): el historial propio.
- `asistente.enviar` y `asistente.reanudar` (escribe, `asistente.editar`, externas: llaman a la API de Anthropic):
  solo una persona desde el CRM (`solo_personas`); un agente recibe FueraDeAlcance.
- `asistente.borrar` (destructiva, `asistente.editar`).
"""

from pydantic import Field

from djangom.acciones import NoEncontrado
from djangom.acciones.registro import Efecto, Entrada, accion

from . import servicios
from .apps import MODULO

VER = f"{MODULO}.ver"
EDITAR = f"{MODULO}.editar"

SIN_ACCION = {
    "sistema": "arma el prompt de sistema; no cambia nada",
    "visibles": "consulta interna de las acciones de lectura",
    "historial": "arma el historial que se manda a la API",
    "responder": "corre al confirmar `asistente.enviar` (on_commit): es la segunda mitad de esa acción",
}


def _momento(valor) -> str:
    return valor.isoformat()


def resumen_conversacion(c) -> dict:
    return {"id": c.pk, "titulo": c.titulo, "contaminada": c.contaminada, "creada": _momento(c.creada),
            "actualizada": _momento(c.actualizada)}  # fmt: skip


class ConversacionesIn(Entrada):
    limite: int = Field(default=50, ge=1, le=500)


@accion("asistente.conversaciones", permiso=VER, efecto=Efecto.LEE, entrada=ConversacionesIn)
def conversaciones(usuario, datos: ConversacionesIn):
    """Las conversaciones propias con el asistente, de la más reciente a la más vieja."""
    qs = servicios.visibles(usuario)
    total = qs.count()
    filas = list(qs[: datos.limite])
    return {"total": total, "ocultas": max(total - len(filas), 0),
            "conversaciones": [resumen_conversacion(c) for c in filas]}  # fmt: skip


class IdIn(Entrada):
    id: int


@accion("asistente.conversacion", permiso=VER, efecto=Efecto.LEE, entrada=IdIn)
def conversacion(usuario, datos: IdIn):
    """Una conversación propia con sus mensajes y las acciones que corrió el asistente en cada uno."""
    c = servicios.visibles(usuario).filter(pk=datos.id).first()
    if c is None:
        raise NoEncontrado(f"No se encontró la conversación {datos.id}.")
    mensajes = [
        {"id": m.pk, "rol": m.rol, "texto": m.texto, "pasos": m.pasos, "motivo": m.motivo, "creado": _momento(m.creado)}
        for m in c.mensajes.all()
    ]
    return {**resumen_conversacion(c), "mensajes": mensajes}


class EnviarIn(Entrada):
    conversacion_id: int | None = None  # sin él, empieza una conversación
    texto: str = Field(min_length=1, max_length=8000)


@accion("asistente.enviar", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=EnviarIn, externa=True,
        servicio=servicios.enviar, solo_personas=servicios.SOLO_PERSONA)  # fmt: skip
def enviar(usuario, datos: EnviarIn):
    """Le escribe al asistente; responde con las acciones que la persona puede correr. Solo una persona."""
    mensaje = servicios.enviar(usuario, datos.conversacion_id, datos.texto)
    return {"conversacion": mensaje.conversacion_id, "mensaje": mensaje.pk}


class ReanudarIn(Entrada):
    conversacion_id: int
    confirmacion_id: int


@accion("asistente.reanudar", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=ReanudarIn, externa=True,
        servicio=servicios.reanudar, solo_personas=servicios.SOLO_PERSONA)  # fmt: skip
def reanudar(usuario, datos: ReanudarIn):
    """Ya aprobada una confirmación del chat, repite esa llamada una vez y el asistente cuenta el resultado."""
    nota = servicios.reanudar(usuario, datos.conversacion_id, datos.confirmacion_id)
    return {"conversacion": nota.conversacion_id, "mensaje": nota.pk}


@accion("asistente.borrar", permiso=EDITAR, efecto=Efecto.DESTRUCTIVA, entrada=IdIn, servicio=servicios.borrar)
def borrar(usuario, datos: IdIn):
    """Borra una conversación propia con todos sus mensajes."""
    servicios.borrar(usuario, datos.id)
    return {"borrada": datos.id}
