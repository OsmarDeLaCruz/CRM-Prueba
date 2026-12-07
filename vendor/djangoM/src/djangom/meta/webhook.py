"""El webhook único de la app: `<montaje>/webhook/`. Sin sesión ni CSRF: lo autentican el handshake y la firma.

GET: si `hub.mode` es «subscribe» y `hub.verify_token` coincide, responde `hub.challenge`; si no, 403.
POST: tamaño (413), firma (401), guardar y enrutar, 200. El duplicado responde 200 y no hace nada. Nada de lo que venga
después de guardar cambia el 200: otro código haría que Meta reintentara hasta por 7 días. Si guardar falla, sale 500 y
ese reintento es justo lo que se quiere.

El cuerpo se lee con `leer_cuerpo` (también chunked) y el tope propio, no con `request.body`: ese corta en DATA_UPLOAD_MAX_MEMORY_SIZE (2.5 MB por defecto) y
Meta manda hasta 3 MB."""

import hashlib
import hmac

from django.core.exceptions import RequestDataTooBig
from django.db import transaction
from django.http import HttpResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

from djangom.conf import ajuste
from djangom.web.cuerpo import leer_cuerpo

from . import enrutador

CABECERA_FIRMA = "X-Hub-Signature-256"
PREFIJO = "sha256="


def _igual(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode(), b.encode())


def firma_valida(cuerpo: bytes, cabecera: str | None) -> bool:
    """HMAC-SHA256 del cuerpo crudo con el secreto de la app, en tiempo constante. Sin secreto configurado no entra nada.
    META_SECRETOS_WEBHOOK suma otros: el panel de Meta da a Instagram Login un secreto propio, aparte del de la app."""
    secretos = [s for s in (ajuste("META_APP_SECRET", ""), *ajuste("META_SECRETOS_WEBHOOK", ())) if s]
    if not secretos or not cabecera or not cabecera.startswith(PREFIJO):
        return False
    recibida = cabecera[len(PREFIJO) :]
    # Sin cortar en el primero que empate: el tiempo no dice cuál de los secretos firmó.
    return any([_igual(hmac.new(s.encode(), cuerpo, hashlib.sha256).hexdigest(), recibida) for s in secretos])


def _maximo() -> int:
    return int(ajuste("META_WEBHOOK_MAX_KB", 3072)) * 1024


def _handshake(request) -> HttpResponse:
    esperado = ajuste("META_VERIFY_TOKEN", "")
    token = request.GET.get("hub.verify_token", "")
    if not esperado or request.GET.get("hub.mode") != "subscribe" or not _igual(esperado, token):
        return HttpResponse(status=403)
    respuesta = HttpResponse(request.GET.get("hub.challenge", ""), content_type="text/plain")
    respuesta["X-Content-Type-Options"] = "nosniff"
    return respuesta


@csrf_exempt
@transaction.non_atomic_requests
@require_http_methods(["GET", "POST"])
def webhook(request):
    if request.method == "GET":
        return _handshake(request)
    try:
        if int(request.headers.get("Content-Length") or 0) > _maximo():
            return HttpResponse(status=413)
    except ValueError:
        return HttpResponse(status=400)
    try:
        cuerpo = leer_cuerpo(request, _maximo())
    except RequestDataTooBig:
        return HttpResponse(status=413)
    if not firma_valida(cuerpo, request.headers.get(CABECERA_FIRMA)):
        return HttpResponse(status=401)
    evento, nuevo = enrutador.guardar(cuerpo)
    if nuevo:
        enrutador.enrutar(evento.pk)
    return HttpResponse(status=200)
