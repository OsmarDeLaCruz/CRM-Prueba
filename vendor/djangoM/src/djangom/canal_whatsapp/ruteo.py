"""Del POST de `whatsapp_business_account` a cada bandeja. Un POST puede traer varios números en lote, así que cada cambio
se guarda como su propio evento de bandeja, con el mismo envoltorio que `normalizar` espera."""

import hashlib
import json

from djangom.bandeja import entrada
from djangom.bandeja.models import Bandeja
from djangom.meta.enrutador import Ruteo

from . import plantillas
from .apps import OBJETO

EVENTOS_PLANTILLA = {
    "message_template_status_update": plantillas.aplicar_estado,
    "message_template_quality_update": plantillas.aplicar_calidad,
    "template_category_update": plantillas.aplicar_categoria,
}


def bandeja_de_numero(phone_number_id: str) -> Bandeja | None:
    return Bandeja.objects.filter(canal=plantillas.SLUG, activa=True, config__phone_number_id=phone_number_id).first()


def manejar(payload: dict) -> Ruteo:
    entregados, ignorados, sin_destino = 0, 0, []
    for fila in payload.get("entry") or []:
        waba = str(fila.get("id") or "")
        for cambio in fila.get("changes") or []:
            campo, valor = cambio.get("field"), cambio.get("value") or {}
            if campo in EVENTOS_PLANTILLA:
                EVENTOS_PLANTILLA[campo](waba, valor)
                entregados += 1
            elif campo == "messages":
                numero = str((valor.get("metadata") or {}).get("phone_number_id") or "")
                bandeja = bandeja_de_numero(numero) if numero else None
                if bandeja is None:
                    sin_destino.append(numero or "sin número")
                    continue
                pieza = {"object": OBJETO, "entry": [{"id": waba, "changes": [cambio]}]}
                crudo = json.dumps(pieza, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
                entrada.recibir(bandeja, hashlib.sha256(crudo).hexdigest(), crudo)
                entregados += 1
            else:
                ignorados += 1
    return Ruteo(entregados=entregados, ignorados=ignorados, sin_destino=tuple(sin_destino))
