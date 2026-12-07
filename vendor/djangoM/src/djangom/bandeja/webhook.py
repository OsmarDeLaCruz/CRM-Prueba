"""El webhook genérico: `POST <montaje>/webhook/<clave de la bandeja>/`. Sin sesión ni CSRF: lo autentica el canal.

En orden: bandeja activa y canal instalado (si no, 404), tamaño (413), `verificar_webhook` (401), guardar el crudo y
responder 200. Nada se procesa aquí: un canal reintenta si tardas, y un error de proceso no debe costar el mensaje. El
reenvío del mismo evento responde 200 y no hace nada. Una excepción de `verificar_webhook` o de la base responde 500: el
canal reintenta y no se pierde."""

from django.core.exceptions import RequestDataTooBig
from django.http import HttpResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from djangom.conf import ajuste
from djangom.web.cuerpo import leer_cuerpo

from . import canales, entrada
from .models import Bandeja


def _maximo() -> int:
    return int(ajuste("BANDEJA_WEBHOOK_MAX_KB", 1024)) * 1024


@csrf_exempt
@require_POST
def webhook(request, clave):
    bandeja = Bandeja.objects.filter(clave=clave, activa=True).first()
    if bandeja is None:
        return HttpResponse(status=404)
    try:
        canal = canales.de_bandeja(bandeja)
    except canales.CanalDesconocido:
        return HttpResponse(status=404)
    try:
        if int(request.headers.get("Content-Length") or 0) > _maximo():
            return HttpResponse(status=413)
    except ValueError:
        return HttpResponse(status=400)
    try:
        cuerpo = leer_cuerpo(request, _maximo())
    except RequestDataTooBig:
        return HttpResponse(status=413)
    if not canal.verificar_webhook(request, bandeja):
        return HttpResponse(status=401)
    entrada.recibir(bandeja, canal.id_evento(request, cuerpo), cuerpo)
    return HttpResponse(status=200)
