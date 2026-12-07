"""Quién y por dónde: la vía, el token y el alcance propio de la operación en curso, para la bitácora y el alcance de
los agentes.

    with contexto.usar(via="cli"):
        acciones.ejecutar("ventas.enviar", usuario, {"id": 7})

Contrato para los transportes de agente (REST, CLI, MCP con OAuth, asistente): el transporte autentica, y corre cada
llamada dentro de `usar(via=<su vía>, token_id=<id del token o de la concesión>, alcance=<alcance propio>)`. El alcance
propio es un dict con el formato de `DJANGOM["ACCIONES_AGENTES"]` (ver djangom.acciones.alcance), validado igual, y se
**intersecta** con el global: lo que niega cualquiera de los dos queda negado, y sus confirmaciones y topes se suman.
Un token nunca amplía lo que permite el CRM. Un `usar` anidado con otro alcance se intersecta con el de afuera: el
alcance solo se angosta. Con un token de djangom.acciones, `tokens.usar_token(token)` arma este contexto.

Vive fuera de `djangom.acciones` porque `auditoria` lo lee y `acciones` depende de `auditoria`; no importa modelos.

Reloj: `ahora()` y `hoy()` son la hora y el día que usa la lógica con plazos (automatizaciones). Una prueba fija el
instante con `with contexto.reloj(momento):` en vez de parchear `django.utils.timezone.now`, que también mueve los
`default=timezone.now` de todos los modelos y deja pruebas que pasan o fallan según la hora real (T3-11, fina
2026-11-01: seis pruebas de avisos fallaban antes de las 9:00).
"""

import copy
from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from datetime import date, datetime

from django.utils import timezone

VIAS = ("web", "mcp", "rest", "cli", "asistente", "automatizacion")


@dataclass(frozen=True)
class Contexto:
    via: str = "web"
    token_id: str = ""
    # Ya se leyó texto de terceros (mensaje, correo, PDF): lo que se haga después pudo venir de una inyección.
    contaminado: bool = False
    # Alcances propios (del token, de la concesión OAuth, del asistente), de afuera hacia adentro; todos se aplican.
    alcances: tuple[dict, ...] = ()
    # La organización con la que se trabaja (djangom.organizacion); None es «Todas».
    organizacion_id: int | None = None

    @property
    def es_agente(self) -> bool:
        """Toda vía que no es la pantalla de una persona: la que revisa el alcance del agente."""
        return self.via != "web"


_actual: ContextVar[Contexto] = ContextVar("djangom_contexto", default=Contexto())  # noqa: B039 - frozen


def actual() -> Contexto:
    return _actual.get()


@contextmanager
def usar(
    *, via: str | None = None, token_id: str | None = None, alcance: dict | None = None, organizacion: int | None = None
) -> Generator[Contexto]:
    """Fija la vía (y el token, un alcance propio y la organización activa) mientras dura el bloque. Lo de afuera se
    conserva si no se pasa.

    Un agente no se vuelve persona: dentro de una vía de agente, pedir `via="web"` es un error. Sin esta regla, una
    acción que abre su propio contexto saltaría el alcance del agente que la llamó. Un alcance propio solo tiene
    sentido en una vía de agente: con "web" también es error, para que no se ignore en silencio.
    """
    base = _actual.get()
    if via is not None and via not in VIAS:
        raise ValueError(f"Vía desconocida: {via!r} (válidas: {', '.join(VIAS)}).")
    if via == "web" and base.es_agente:
        raise PermissionError(f"Una operación que entró por {base.via!r} no puede seguir como 'web'.")
    alcances = base.alcances
    if alcance is not None:
        from djangom.acciones.alcance import validar_propio

        validar_propio(alcance, "alcance propio")
        alcances = (*alcances, copy.deepcopy(alcance))  # una copia: quien llama no lo cambia a media operación
    nuevo = replace(
        base, via=via or base.via, token_id=base.token_id if token_id is None else token_id, alcances=alcances,
        organizacion_id=base.organizacion_id if organizacion is None else organizacion,
    )  # fmt: skip
    if nuevo.alcances and not nuevo.es_agente:
        raise ValueError("Un alcance propio solo aplica a una vía de agente, no a 'web'.")
    marca = _actual.set(nuevo)
    try:
        yield nuevo
    finally:
        _actual.reset(marca)


def fijar_organizacion(pk: int | None) -> None:
    """Cambia la activa de aquí al final del bloque de `usar` en curso: los pasos siguientes de un lote ya la llevan."""
    _actual.set(replace(_actual.get(), organizacion_id=pk))


def contaminar() -> None:
    """Marca que la operación en curso ya leyó texto de terceros. No se quita dentro del mismo bloque de `usar`."""
    _actual.set(replace(_actual.get(), contaminado=True))


# Global y no ContextVar: el reloj de una prueba debe verlo también el hilo que la prueba arranca.
_reloj_fijo: datetime | None = None


def ahora() -> datetime:
    """El instante actual, o el fijado por `reloj`. Con zona horaria, como `timezone.now()`."""
    return _reloj_fijo if _reloj_fijo is not None else timezone.now()


def hoy() -> date:
    """El día de `ahora()` en la zona del proyecto."""
    return timezone.localdate(ahora())


@contextmanager
def reloj(momento: datetime) -> Generator[datetime]:
    """Fija `ahora()` en `momento` mientras dura el bloque. Solo para pruebas; anidable."""
    global _reloj_fijo
    if timezone.is_naive(momento):
        raise ValueError("El reloj necesita un datetime con zona horaria.")
    previo, _reloj_fijo = _reloj_fijo, momento
    try:
        yield momento
    finally:
        _reloj_fijo = previo
