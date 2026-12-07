"""Webhook entrante: `POST /automatizaciones/webhook/<token>/` con JSON firmado (ver `webhooks.py`).

En orden: el token es de una regla activa por webhook (si no, 404: un token que no existe y una regla pausada se ven
igual), el cuerpo no pasa de AUTOMATIZACIONES_WEBHOOK_MAX_KB (256; si no, 413), la regla no pasa de
AUTOMATIZACIONES_WEBHOOK_POR_MINUTO (60) peticiones por minuto (429; cuentan también las de firma mala), la firma
`X-Djangom-Firma` es la del cuerpo con el secreto de la regla (401) y el cuerpo es JSON (400). Entonces responde 202 y
crea el disparo con la clave `webhook:<X-Djangom-Id>` (o el sha256 del cuerpo si no viene): el mismo envío repetido
no dispara dos veces. Las respuestas no dicen más que su código.

El cuerpo es texto de terceros: la ejecución queda `contaminada` y sus pasos corren con `contexto.contaminar()`.
Variables: `{{webhook.cuerpo.x}}`, `{{webhook.id}}` y `{{disparo.fecha}}`.
"""

import hashlib
import json
import time

from django.core.cache import cache
from django.core.exceptions import RequestDataTooBig
from django.http import JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from djangom.conf import ajuste
from djangom.web.cuerpo import leer_cuerpo

from . import motor, webhooks
from .models import Regla, TipoDisparador

ID_MAX = 100


def _respuesta(estado: int) -> JsonResponse:
    return JsonResponse({"estado": estado}, status=estado)


def _excede_tasa(regla_id: int) -> bool:
    """Ventana fija de un minuto en la caché de Django.

    shortcut: con LocMemCache cada proceso cuenta lo suyo; con varios procesos web, una caché compartida (Redis o la
    de base de datos) para que el tope sea el de la regla y no el de cada proceso."""
    tope = int(ajuste("AUTOMATIZACIONES_WEBHOOK_POR_MINUTO", 60))
    llave = f"djangom_autom_webhook:{regla_id}:{int(time.time() // 60)}"
    cache.add(llave, 0, timeout=90)
    try:
        cuenta = cache.incr(llave)
    except ValueError:  # la llave venció entre add e incr
        cache.set(llave, 1, timeout=90)
        cuenta = 1
    return cuenta > tope


@csrf_exempt
@require_POST
def webhook(request, token: str):
    regla = Regla.objects.filter(
        webhook_token_hash=webhooks.hash_token(token), activa=True, disparador_tipo=TipoDisparador.WEBHOOK
    ).first()
    if regla is None or not regla.webhook_secreto:
        return _respuesta(404)
    maximo = int(ajuste("AUTOMATIZACIONES_WEBHOOK_MAX_KB", 256)) * 1024
    try:
        declarado = int(request.headers.get("Content-Length") or 0)
    except ValueError:
        return _respuesta(400)
    if declarado > maximo:
        return _respuesta(413)
    if _excede_tasa(regla.pk):
        return _respuesta(429)
    try:
        cuerpo = leer_cuerpo(request, maximo)
    except RequestDataTooBig:
        return _respuesta(413)
    if not webhooks.firma_valida(regla.webhook_secreto, cuerpo, request.headers.get(webhooks.ENCABEZADO_FIRMA, "")):
        return _respuesta(401)
    try:
        datos = json.loads(cuerpo)
    except (ValueError, UnicodeDecodeError):
        return _respuesta(400)
    ident = (request.headers.get(webhooks.ENCABEZADO_ID) or "").strip()
    if not ident:
        ident = hashlib.sha256(cuerpo).hexdigest()
    elif len(ident) > ID_MAX or not ident.isprintable():
        ident = "sha256:" + hashlib.sha256(ident.encode()).hexdigest()
    variables = {
        "webhook": {"cuerpo": datos, "id": ident},
        "disparo": {"tipo": "webhook", "fecha": timezone.localtime().isoformat()},
    }
    ejecucion = motor.crear_disparo_de(regla, f"webhook:{ident}", variables, contaminada=True)
    if ejecucion is not None:
        motor.despachar(ejecucion)  # en línea corre aquí mismo; con Procrastinate, encola
    return _respuesta(202)
