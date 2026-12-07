"""`@idempotente`: el mismo POST con la misma `X-DM-Clave` corre la vista una sola vez (ver el docstring del módulo)."""

import hashlib
import re
from datetime import timedelta
from functools import wraps

from django.db import IntegrityError, router, transaction
from django.http import HttpResponse, JsonResponse
from django.utils import timezone

from djangom.conf import ajuste

from .models import Envio

CABECERA_CLAVE = "X-DM-Clave"
CABECERA_USUARIO = "X-DM-Usuario"
# Lo que el cliente lee: `hecho` o `repetido` confirman el envío (solo entonces borra el pendiente); `otra-persona`,
# `en-curso`, `conflicto` y `clave` distinguen los rechazos. Un 2xx sin la marca no confirma nada: puede ser un portal
# cautivo, un login ajeno o una vista sin @idempotente.
CABECERA_ENVIO = "X-DM-Envio"
CONFIRMADO = ("hecho", "repetido")
_CLAVE_VALIDA = re.compile(r"^[A-Za-z0-9-]{8,64}$")
FUERA_DE_HUELLA = {"csrfmiddlewaretoken"}  # rota al volver a entrar: el mismo pendiente lo trae distinto


def clave_de(request) -> str:
    """La clave del envío que atiende la vista (vacía si no vino): pásala a `ejecutar(..., clave_idempotencia=)`."""
    return getattr(request, "dm_clave", "")


FORMULARIO = ("multipart/form-data", "application/x-www-form-urlencoded")


def huella(request) -> str:
    """sha256 de la ruta, el query string y los campos y archivos del POST; de un cuerpo que no es formulario (JSON),
    el cuerpo crudo. Un formulario no va crudo: cada FormData lleva su propio boundary. Sin query string ni cuerpo
    JSON la huella es la de antes, así que las claves ya guardadas siguen valiendo."""
    h = hashlib.sha256(request.path.encode())
    for nombre in sorted(request.GET):
        for valor in request.GET.getlist(nombre):
            h.update(b"\0q" + nombre.encode() + b"\0" + valor.encode())
    if request.content_type not in FORMULARIO:
        cuerpo = request.body
        if cuerpo:
            h.update(b"\0b" + cuerpo)
        return h.hexdigest()
    for nombre in sorted(request.POST):
        if nombre in FUERA_DE_HUELLA:
            continue
        for valor in request.POST.getlist(nombre):
            h.update(b"\0c" + nombre.encode() + b"\0" + valor.encode())
    for nombre in sorted(request.FILES):
        for archivo in request.FILES.getlist(nombre):
            h.update(
                b"\0a" + nombre.encode() + b"\0" + (archivo.name or "").encode() + b"\0" + str(archivo.size).encode()
            )
            for trozo in archivo.chunks():
                h.update(trozo)
            archivo.seek(0)
    return h.hexdigest()


def _rechazo(texto: str, codigo: int, motivo: str, **extra) -> JsonResponse:
    respuesta = JsonResponse({"ok": False, "error": texto, **extra}, status=codigo)
    respuesta[CABECERA_ENVIO] = motivo
    return respuesta


def _repetir(envio: Envio) -> HttpResponse:
    if 300 <= (envio.codigo or 200) < 400:  # guardado antes de que los 3xx se guardaran como JSON
        respuesta = _como_json(HttpResponse(headers={"Location": envio.ubicacion}))
        respuesta[CABECERA_ENVIO] = "repetido"
        return respuesta
    respuesta = HttpResponse(envio.cuerpo, status=envio.codigo or 200, content_type=envio.tipo or None)
    respuesta[CABECERA_ENVIO] = "repetido"
    return respuesta


def _reservar(request, clave: str, firma: str):
    """La fila `en_curso` en su propia transacción (la restricción única deja pasar a uno), o la respuesta para el que
    llegó segundo. Una reserva más vieja que SINCONEXION_RESERVA_MINUTOS es de un proceso que murió: su vista corría en
    la misma transacción que la marca de `hecho`, así que se revirtió entera y se puede tomar de nuevo."""
    alias = router.db_for_write(Envio)
    for _ in range(2):
        try:
            with transaction.atomic(using=alias):
                return Envio.objects.create(
                    clave=clave, usuario=request.user, ruta=request.path[:500], huella=firma
                ), None
        except IntegrityError:
            otro = Envio.objects.using(alias).filter(clave=clave).first()
            if otro is None:
                continue
            if otro.usuario_id != request.user.pk:
                return None, _rechazo("Esa clave de envío es de otra persona.", 409, "conflicto")
            if otro.huella != firma:
                return None, _rechazo("Esa clave ya se usó con otros datos.", 409, "conflicto")
            if otro.estado == Envio.Estado.HECHO:
                return None, _repetir(otro)
            vencida = timezone.now() - timedelta(minutes=ajuste("SINCONEXION_RESERVA_MINUTOS", 10))
            if otro.actualizado >= vencida:
                return None, _en_curso()
            Envio.objects.using(alias).filter(pk=otro.pk, estado=Envio.Estado.EN_CURSO).delete()
    return None, _en_curso()


def _como_json(respuesta) -> JsonResponse:
    """Un 3xx para la cola: fetch seguiría la redirección y la respuesta final ya no traería X-DM-Envio, así que el
    cliente nunca vería el envío confirmado. Va como 200 JSON con el destino; el formulario abierto navega ahí."""
    return JsonResponse({"ok": True, "redirigir": respuesta.get("Location", "")})


def _reserva_propia(envio: Envio):
    # pk, estado y fecha de creación: si otro proceso retomó la reserva vencida (la borró y creó la suya), no es esta;
    # la fecha cubre que SQLite reutilice el rowid de una fila borrada.
    return Envio.objects.filter(pk=envio.pk, estado=Envio.Estado.EN_CURSO, creado=envio.creado)


def _guardar(envio: Envio, respuesta) -> bool:
    """Marca `hecho` la reserva propia; False si ya no es suya (otro proceso la retomó por vencida). Solo guarda el
    cuerpo si es JSON: es lo único que el cliente lee de la respuesta (lo pasa a `dm:guardado`)."""
    maximo = ajuste("SINCONEXION_RESPUESTA_MAX", 64 * 1024)
    tipo = respuesta.get("Content-Type", "")
    cuerpo = ""
    if "application/json" in tipo and not getattr(respuesta, "streaming", False) and len(respuesta.content) <= maximo:
        cuerpo = respuesta.content.decode(respuesta.charset or "utf-8", errors="replace")
    return bool(_reserva_propia(envio).update(
        estado=Envio.Estado.HECHO, codigo=respuesta.status_code, tipo=tipo[:120],
        ubicacion=respuesta.get("Location", "")[:500], cuerpo=cuerpo, actualizado=timezone.now(),
    ))  # fmt: skip


def _en_curso() -> JsonResponse:
    respuesta = _rechazo("Este envío se está procesando; se reintenta solo.", 503, "en-curso")
    respuesta["Retry-After"] = "3"
    return respuesta


def idempotente(vista):
    """Decorador de una vista que recibe POST. Sin `X-DM-Clave`, o sin sesión, la vista corre como siempre."""

    @wraps(vista)
    def envoltura(request, *args, **kwargs):
        clave = request.headers.get(CABECERA_CLAVE, "")
        if request.method != "POST" or not clave or not request.user.is_authenticated:
            return vista(request, *args, **kwargs)
        if not _CLAVE_VALIDA.match(clave):
            return _rechazo("La clave del envío no es válida.", 400, "clave")
        autor = request.headers.get(CABECERA_USUARIO, "")
        if autor and autor != str(request.user.pk):
            # La sesión es de otra persona (teléfono compartido): el pendiente espera a su autor, no se rechaza.
            return _rechazo("Este pendiente es de otra persona: que entre ella para subirlo.", 409, "otra-persona")
        envio, respuesta = _reservar(request, clave, huella(request))
        if respuesta is not None:
            return respuesta
        request.dm_clave = clave
        alias = router.db_for_write(Envio)
        try:
            with transaction.atomic(using=alias):
                respuesta = vista(request, *args, **kwargs)
                if callable(getattr(respuesta, "render", None)) and not getattr(respuesta, "is_rendered", True):
                    respuesta = respuesta.render()  # un TemplateResponse sin renderizar no tiene `content`
                if 300 <= respuesta.status_code < 400:
                    respuesta = _como_json(respuesta)
                if not 200 <= respuesta.status_code < 300:
                    # Un 4xx o 5xx suelta la clave para el reintento: lo que la vista escribió no puede quedarse, o el
                    # reintento lo haría dos veces.
                    transaction.set_rollback(True, using=alias)
                elif not _guardar(envio, respuesta):
                    # La vista tardó más que SINCONEXION_RESERVA_MINUTOS y otro proceso retomó la clave: el suyo es el
                    # que vale. Lo de esta corrida se revierte y el cliente repite (recibirá la respuesta del otro).
                    transaction.set_rollback(True, using=alias)
                    return _en_curso()
        except BaseException:
            _reserva_propia(envio).delete()
            raise
        if not 200 <= respuesta.status_code < 300:
            _reserva_propia(envio).delete()
        else:
            respuesta[CABECERA_ENVIO] = "hecho"
        return respuesta

    return envoltura


class Idempotente:
    """Mixin para vistas de clase: `class Alta(Idempotente, View)`. Lo mismo que `@idempotente` sobre `dispatch`."""

    def dispatch(self, request, *args, **kwargs):
        return idempotente(super().dispatch)(request, *args, **kwargs)


def purgar(dias: int = 90) -> int:
    """Borra los envíos de hace más de `dias`. Nunca menos de lo que un pendiente puede tardar en subir: si su fila se
    purga antes, el reintento ya no se reconoce y la vista se vuelve a ejecutar."""
    borrados, _ = Envio.objects.filter(creado__lt=timezone.now() - timedelta(days=dias)).delete()
    return borrados
