"""Del POST de `page` a cada bandeja. Un POST puede traer varias Páginas en lote: cada entrada se guarda como su propio evento
de bandeja, con el envoltorio que `normalizar` espera."""

import hashlib
import json

from djangom.bandeja import entrada
from djangom.bandeja.models import Bandeja
from djangom.meta.enrutador import Ruteo

from . import plantillas
from .apps import OBJETO

CANALES = ("messaging", "standby")


def bandeja_de_pagina(page_id: str) -> Bandeja | None:
    return Bandeja.objects.filter(canal=plantillas.SLUG, activa=True, config__page_id=page_id).first()


def manejar(payload: dict) -> Ruteo:
    entregados, ignorados, sin_destino = 0, 0, []
    for fila in payload.get("entry") or []:
        if not any(fila.get(canal) for canal in CANALES):
            ignorados += 1
            continue
        pagina = str(fila.get("id") or "")
        bandeja = bandeja_de_pagina(pagina) if pagina else None
        if bandeja is None:
            sin_destino.append(pagina or "sin Página")
            continue
        pieza = {"object": OBJETO, "entry": [fila]}
        crudo = json.dumps(pieza, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
        entrada.recibir(bandeja, hashlib.sha256(crudo).hexdigest(), crudo)
        entregados += 1
    return Ruteo(entregados=entregados, ignorados=ignorados, sin_destino=tuple(sin_destino))
