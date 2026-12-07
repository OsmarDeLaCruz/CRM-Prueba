"""Del POST de `object=instagram` a cada bandeja. Un POST puede traer varias cuentas y varios eventos en lote, así que cada uno
se guarda como su propio evento de bandeja, con el mismo envoltorio que `normalizar` espera."""

import hashlib
import json

from djangom.bandeja import entrada
from djangom.bandeja.models import Bandeja
from djangom.meta.enrutador import Ruteo

from .apps import OBJETO, SLUG

CAMPOS_COMENTARIO = ("comments", "live_comments")


def bandeja_de_cuenta(ig_id: str) -> Bandeja | None:
    return Bandeja.objects.filter(canal=SLUG, activa=True, config__ig_id=ig_id).first()


def _json(valor) -> bytes:
    return json.dumps(valor, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def _guardar(bandeja, ig_id: str, tiempo, llave: str, evento) -> None:
    """`time` va en el crudo y no en la huella: es la hora del aviso, y un reintento de Meta puede traer otra."""
    pieza = {"object": OBJETO, "entry": [{"id": ig_id, "time": tiempo, llave: [evento]}]}
    huella = hashlib.sha256(_json({"id": ig_id, llave: evento})).hexdigest()
    entrada.recibir(bandeja, huella, _json(pieza))


def manejar(payload: dict) -> Ruteo:
    entregados, ignorados, sin_destino = 0, 0, []
    for fila in payload.get("entry") or []:
        ig_id, tiempo = str(fila.get("id") or ""), fila.get("time")
        piezas = [("messaging", evento) for evento in fila.get("messaging") or []]
        for cambio in fila.get("changes") or []:
            if cambio.get("field") in CAMPOS_COMENTARIO:
                piezas.append(("changes", cambio))
            else:
                ignorados += 1
        if not piezas:
            continue
        bandeja = bandeja_de_cuenta(ig_id) if ig_id else None
        if bandeja is None:
            sin_destino.append(ig_id or "sin cuenta")
            continue
        for llave, evento in piezas:
            _guardar(bandeja, ig_id, tiempo, llave, evento)
            entregados += 1
    return Ruteo(entregados=entregados, ignorados=ignorados, sin_destino=tuple(sin_destino))
