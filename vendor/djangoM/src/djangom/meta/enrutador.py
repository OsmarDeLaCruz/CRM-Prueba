"""Del POST guardado al canal que le toca, según `object`. Cada canal registra su manejador en el `ready()` de su app:
por eso Instagram y Messenger podrán entrar sin tocar esto, y lo que llega de un `object` sin canal instalado se conserva
como `sin_destino` en vez de perderse."""

import hashlib
import json
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta

from django.db import IntegrityError, router, transaction
from django.db.models import F
from django.utils import timezone

from .models import EstadoEvento, EventoMeta

log = logging.getLogger(__name__)

ESPERA_BASE = 60
ESPERA_TOPE = 3600
MAX_ERROR = 2000


@dataclass(frozen=True)
class Ruteo:
    """Lo que hizo un manejador. `sin_destino`: ids de los activos que llegaron y nadie atiende."""

    entregados: int = 0
    ignorados: int = 0
    sin_destino: tuple[str, ...] = ()


_objetos: dict[str, Callable[[dict], Ruteo]] = {}


def registrar_objeto(objeto: str, manejador: Callable[[dict], Ruteo]) -> None:
    _objetos[objeto] = manejador


def quitar_objeto(objeto: str) -> None:
    """Para las pruebas."""
    _objetos.pop(objeto, None)


def base() -> str:
    return router.db_for_write(EventoMeta)


def _decodificar(crudo: bytes) -> dict | None:
    try:
        payload = json.loads(crudo)
    except ValueError:
        return None
    if isinstance(payload, list) and payload and all(isinstance(p, dict) for p in payload):
        # Los ejemplos de webhooks de Instagram envuelven la notificación en un arreglo; otros la mandan como objeto.
        objetos = {p.get("object") for p in payload}
        if len(objetos) == 1:
            return {"object": objetos.pop(), "entry": [e for p in payload for e in p.get("entry") or []]}
    return payload if isinstance(payload, dict) else None


def guardar(cuerpo: bytes) -> tuple[EventoMeta, bool]:
    """Guarda el POST con firma ya revisada. (evento, False) si ya estaba: Meta reintenta con los mismos bytes."""
    id_evento = hashlib.sha256(cuerpo).hexdigest()
    payload = _decodificar(cuerpo) or {}
    objeto = str(payload.get("object") or "")[:40]
    try:
        with transaction.atomic(using=base()):
            return EventoMeta.objects.create(objeto=objeto, id_evento=id_evento, crudo=cuerpo), True
    except IntegrityError:
        return EventoMeta.objects.get(id_evento=id_evento), False


def _desenlace(evento: EventoMeta) -> tuple[str, str]:
    """(estado, nota) tras correr el manejador; solo una excepción lo deja pendiente."""
    payload = _decodificar(bytes(evento.crudo))
    if payload is None:
        return EstadoEvento.INVALIDO, "El cuerpo no es un objeto JSON."
    manejador = _objetos.get(evento.objeto)
    if manejador is None:
        return EstadoEvento.SIN_DESTINO, f"No hay canal instalado para «{evento.objeto}»."
    ruteo = manejador(payload)
    if ruteo.sin_destino:
        return EstadoEvento.SIN_DESTINO, f"Sin bandeja para: {', '.join(sorted(set(ruteo.sin_destino)))}."
    if not ruteo.entregados:
        return EstadoEvento.IGNORADO, ""
    return EstadoEvento.ENRUTADO, ""


def enrutar(evento_id: int) -> str | None:
    """Enruta un evento pendiente y devuelve su estado. Una falla queda anotada para `barrer`: el crudo está a salvo y
    Meta ya recibió su 200."""
    try:
        with transaction.atomic(using=base()):
            evento = EventoMeta.objects.select_for_update().filter(pk=evento_id, estado=EstadoEvento.PENDIENTE).first()
            if evento is None:
                return None
            evento.estado, evento.error = _desenlace(evento)
            evento.proximo_intento, evento.enrutado_en = None, timezone.now()
            evento.save(update_fields=["estado", "error", "proximo_intento", "enrutado_en"])
            return evento.estado
    except Exception as error:
        log.exception("No se pudo enrutar el evento de Meta %s", evento_id)
        intentos = (EventoMeta.objects.filter(pk=evento_id).values_list("intentos", flat=True).first() or 0) + 1
        espera = min(ESPERA_BASE * 2 ** (intentos - 1), ESPERA_TOPE)
        EventoMeta.objects.filter(pk=evento_id).update(
            intentos=F("intentos") + 1, error=str(error)[:MAX_ERROR], proximo_intento=timezone.now() + timedelta(seconds=espera)
        )
        return EstadoEvento.PENDIENTE


def reenrutar_sin_destino(objeto: str) -> int:
    """Lo que esperaba a que se conectara un activo. No duplica: la bandeja deduplica por contenido y por id de mensaje."""
    resumen = 0
    filas = EventoMeta.objects.filter(objeto=objeto, estado=EstadoEvento.SIN_DESTINO)
    for pk in list(filas.order_by("pk").values_list("pk", flat=True)):
        EventoMeta.objects.filter(pk=pk).update(estado=EstadoEvento.PENDIENTE, intentos=0, error="")
        resumen += int(enrutar(pk) == EstadoEvento.ENRUTADO)
    return resumen
