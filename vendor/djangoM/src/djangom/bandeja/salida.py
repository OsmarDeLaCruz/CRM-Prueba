"""Lo que sale a un canal. La llamada al canal va fuera de toda transacción y reclama el mensaje con un UPDATE
condicional: dos trabajos sobre el mismo mensaje no mandan dos veces. Los acuses solo avanzan (`avanzar`)."""

import logging
import mimetypes
import threading
from datetime import timedelta
from functools import partial

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.core.files.base import ContentFile
from django.db import IntegrityError, transaction
from django.db.models import Exists, F, OuterRef, Q, Subquery
from django.utils import timezone

from djangom.acciones.models import Evento
from djangom.adjuntos import firmas
from djangom.adjuntos import servicios as adjuntos
from djangom.candados import bloquear
from djangom.conf import ajuste

from . import canales, colas
from .models import (
    AcuseAdelantado,
    AdjuntoDeMensaje,
    Cambio,
    Conversacion,
    Direccion,
    EstadoAdjunto,
    EstadoEntrega,
    Mensaje,
    TipoMensaje,
    base,
)

log = logging.getLogger(__name__)

EVENTO_FALLIDO = "bandeja.envio_fallido"
# Fallido queda entre enviado y entregado: gana a lo que no se ha entregado, y un acuse de entrega posterior es prueba de
# que sí llegó.
ORDEN = {
    EstadoEntrega.EN_COLA: 0, EstadoEntrega.ENVIADO: 1, EstadoEntrega.FALLIDO: 2, EstadoEntrega.ENTREGADO: 3,
    EstadoEntrega.LEIDO: 4,
}  # fmt: skip
ESPERA_BASE = 30
ESPERA_TOPE = 3600
# Más que esto a media llamada es un proceso muerto: otro trabajo puede volver a intentar.
BLOQUEO_MINUTOS = 5


def intentos_max() -> int:
    return int(ajuste("BANDEJA_SALIDA_INTENTOS", 6))


def tipo_de_mime(mime: str) -> str:
    base = (mime or "").split("/")[0]
    return {"image": TipoMensaje.IMAGEN, "video": TipoMensaje.VIDEO, "audio": TipoMensaje.AUDIO}.get(
        base, TipoMensaje.DOCUMENTO
    )


def avanzar(mensaje: Mensaje, nuevo: str, *, error: str = "") -> bool:
    """Aplica un acuse si lo hace avanzar; un `entregado` que llega después de `leido` no lo regresa."""
    if nuevo not in ORDEN:
        log.warning("Acuse desconocido %r para el mensaje %s", nuevo, mensaje.pk)
        return False
    menores = [e for e, rango in ORDEN.items() if rango < ORDEN[nuevo]]
    campos = {"estado": nuevo, "error": error[:2000] if nuevo == EstadoEntrega.FALLIDO else ""}
    if not Mensaje.objects.filter(pk=mensaje.pk, estado__in=menores).update(**campos):
        return False
    antes = mensaje.estado
    mensaje.estado, mensaje.error = campos["estado"], campos["error"]
    if EstadoEntrega.FALLIDO in (nuevo, antes):
        refrescar_saliente(mensaje.conversacion_id)
    if antes == EstadoEntrega.EN_COLA:
        transaction.on_commit(partial(_siguiente, mensaje.conversacion_id), robust=True, using=base())
    Cambio.anotar(mensaje.conversacion, "estado_mensaje")
    if nuevo == EstadoEntrega.FALLIDO:
        Evento.objects.create(
            nombre=EVENTO_FALLIDO, content_type=ContentType.objects.get_for_model(Mensaje), object_id=str(mensaje.pk),
            datos={"accion": None, "salida": {"bandeja": mensaje.bandeja_id, "conversacion": mensaje.conversacion_id,
                                              "mensaje": mensaje.pk, "error": campos["error"]}},
        )  # fmt: skip
    return True


def refrescar_saliente(conversacion_id: int) -> None:
    """Recalcula `ultimo_saliente_en` en la base, sin leer antes: cada camino que crea, falla o reintenta un saliente
    llama aquí, y dos a la vez dejan el mismo valor."""
    ultimo = (
        Mensaje.objects.filter(conversacion_id=OuterRef("pk"), direccion=Direccion.SALIENTE)
        .exclude(estado=EstadoEntrega.FALLIDO).order_by("-momento", "-pk").values("momento")[:1]
    )  # fmt: skip
    Conversacion.objects.filter(pk=conversacion_id).update(ultimo_saliente_en=Subquery(ultimo))


def crear_saliente(conversacion: Conversacion, *, cuerpo: str = "", tipo: str = TipoMensaje.TEXTO, usuario=None,
                   por_bot: bool = False, plantilla=None, id_respuesta_a: str = "",
                   contaminado: bool = False) -> Mensaje:  # fmt: skip
    """Crea el mensaje en cola y programa su envío al confirmar. Lo que el canal admite lo revisa quien llama.

    La conversación queda bloqueada hasta confirmar: el orden de salida es por `pk`, y sin candado un saliente con `pk`
    menor que confirma tarde no lo vería el `anterior_en_cola` del siguiente, que saldría antes. Quien llama ya suele
    tenerla bloqueada (`servicios._bloquear`, el puente del bot); volver a pedirla en la misma transacción no espera."""
    with transaction.atomic(using=base()):
        bloquear(Conversacion.objects.filter(pk=conversacion.pk)).values_list("pk", flat=True).first()
        return _crear_saliente(conversacion, cuerpo=cuerpo, tipo=tipo, usuario=usuario, por_bot=por_bot,
                               plantilla=plantilla, id_respuesta_a=id_respuesta_a, contaminado=contaminado)  # fmt: skip


def _crear_saliente(conversacion, *, cuerpo, tipo, usuario, por_bot, plantilla, id_respuesta_a, contaminado) -> Mensaje:
    ahora = timezone.now()
    mensaje = Mensaje.objects.create(
        bandeja_id=conversacion.bandeja_id, conversacion=conversacion, direccion=Direccion.SALIENTE, tipo=tipo,
        cuerpo=cuerpo, plantilla=plantilla, id_respuesta_a=id_respuesta_a, estado=EstadoEntrega.EN_COLA,
        enviado_por=usuario, por_bot=por_bot, contaminado=contaminado, proximo_intento=ahora,
    )  # fmt: skip
    Conversacion.objects.filter(pk=conversacion.pk).update(ultima_actividad_en=ahora)
    refrescar_saliente(conversacion.pk)
    Cambio.anotar(conversacion, "mensaje")
    programar_envio(mensaje)
    return mensaje


def programar_envio(mensaje: Mensaje) -> None:
    transaction.on_commit(partial(_despachar_envio, mensaje.pk, mensaje.conversacion_id), robust=True, using=base())


def _despachar_envio(mensaje_id: int, conversacion_id: int) -> None:
    from . import tareas

    colas.despachar(tareas.encolar_envio, mensaje_id, conversacion_id, en_el_momento=partial(enviar, mensaje_id))


def anterior_en_cola():
    """Para `Exists`: un saliente más viejo de la misma conversación que aún no le llega al proveedor (en cola, con
    `proximo_intento` y sin `id_externo`; en vuelo incluido). Mientras lo haya, el de atrás espera aunque su turno ya
    llegó: un reintento con espera no deja pasar a los que siguen. Lo ligado por eco ya salió y no frena a nadie."""
    return Mensaje.objects.filter(conversacion_id=OuterRef("conversacion_id"), pk__lt=OuterRef("pk"),
                                  direccion=Direccion.SALIENTE, estado=EstadoEntrega.EN_COLA,
                                  proximo_intento__isnull=False, id_externo__isnull=True)  # fmt: skip


def vencido(ahora) -> Q:
    """Le toca intentar: su `proximo_intento` ya pasó. Un nulo nunca es reclamable (ver `reclamables`)."""
    return Q(proximo_intento__lte=ahora)


def libre(ahora) -> Q:
    """Nadie lo está mandando, o quien lo tomó lleva tanto que se da por muerto."""
    return Q(enviando_desde__isnull=True) | Q(enviando_desde__lt=ahora - timedelta(minutes=BLOQUEO_MINUTOS))


def reclamables(ahora):
    """Los salientes que `_reclamar` aceptaría ahora: en cola, libres, vencidos, al frente de su conversación y sin
    `id_externo`. Lo comparten el reclamo, el relevo y el barrido.

    Invariante: un saliente «en cola» por mandar siempre lleva `proximo_intento` (`crear_saliente` y `reintentar` lo ponen
    en ahora; un reintento, en su espera). «En cola» con `proximo_intento` nulo, o con `id_externo`, es lo ligado por eco
    (`_ligar_por_clave` de WhatsApp y Messenger, `_eco` de Instagram): el proveedor ya lo tiene y falta el acuse. Eso no
    se reclama, que sería mandarlo dos veces, ni frena a los de atrás (`anterior_en_cola`)."""
    return Mensaje.objects.filter(
        libre(ahora), vencido(ahora), ~Exists(anterior_en_cola()), direccion=Direccion.SALIENTE, estado=EstadoEntrega.EN_COLA,
        id_externo__isnull=True,
    )  # fmt: skip


def _reclamar(mensaje_id: int) -> bool:
    ahora = timezone.now()
    return bool(reclamables(ahora).filter(pk=mensaje_id).update(enviando_desde=ahora, intentos=F("intentos") + 1))


_relevo = threading.local()


def _siguiente(conversacion_id: int) -> None:
    """Al salir o fallar para siempre el que iba al frente (`avanzar` desde «en cola»), el siguiente no espera al barrido.

    En línea, despachar es mandar en el acto, y ese envío vuelve a llamar aquí desde su `on_commit`: con cientos en cola la
    pila crecía hasta RecursionError. La primera llamada del hilo hace el bucle; las de adentro solo dejan la conversación
    pendiente y regresan."""
    pendientes = getattr(_relevo, "pendientes", None)
    if pendientes is not None:
        pendientes.append(conversacion_id)
        return
    _relevo.pendientes = pendientes = [conversacion_id]
    try:
        while pendientes:
            cid = pendientes.pop(0)
            try:
                siguiente = (
                    reclamables(timezone.now()).filter(conversacion_id=cid).order_by("pk").values_list("pk", flat=True).first()
                )
                if siguiente is not None:
                    _despachar_envio(siguiente, cid)
            except Exception:
                # Una conversación que truena no tira el relevo de las demás; la suya la recoge el barrido.
                log.exception("Falló el relevo de salientes de la conversación %s", cid)
    finally:
        _relevo.pendientes = None


def enviar(mensaje_id: int) -> Mensaje | None:
    """Un intento de envío. None si no le toca: otro lo tiene, ya salió, o aún no vence su espera."""
    if not _reclamar(mensaje_id):
        return None
    mensaje = Mensaje.objects.select_related("bandeja", "conversacion__identidad").get(pk=mensaje_id)
    try:
        resultado = canales.de_bandeja(mensaje.bandeja).enviar(mensaje)
        if not isinstance(resultado, canales.ResultadoEnvio):
            raise TypeError(f"{mensaje.bandeja.canal}.enviar devolvió {type(resultado).__name__}.")
    except canales.CanalDesconocido as error:
        resultado = canales.ResultadoEnvio.definitivo(str(error))
    except Exception as error:
        log.exception("Falló el envío del mensaje %s", mensaje_id)
        resultado = canales.ResultadoEnvio.reintentar(str(error) or type(error).__name__)
    with transaction.atomic(using=base()):
        _aplicar_resultado(mensaje, resultado)
    mensaje.refresh_from_db()
    return mensaje


def _aplicar_resultado(mensaje: Mensaje, resultado: canales.ResultadoEnvio) -> None:
    if resultado.ok:
        id_externo = resultado.id_externo[:255] or None
        try:
            with transaction.atomic(using=base()):
                Mensaje.objects.filter(pk=mensaje.pk).update(id_externo=id_externo, enviando_desde=None,
                                                             proximo_intento=None, error="")  # fmt: skip
        except IntegrityError:
            Mensaje.objects.filter(pk=mensaje.pk).update(enviando_desde=None, proximo_intento=None)
            avanzar(mensaje, EstadoEntrega.FALLIDO, error=f"El canal devolvió un id repetido: {id_externo}.")
            return
        mensaje.id_externo = id_externo
        avanzar(mensaje, EstadoEntrega.ENVIADO)
        if id_externo:
            _aplicar_acuses_adelantados(mensaje)
        return
    if resultado.reintentable and mensaje.intentos < intentos_max():
        espera = max(resultado.espera_segundos, min(ESPERA_BASE * 2 ** (mensaje.intentos - 1), ESPERA_TOPE))
        Mensaje.objects.filter(pk=mensaje.pk).update(
            enviando_desde=None, error=resultado.error[:2000], proximo_intento=timezone.now() + timedelta(seconds=espera)
        )
        return
    Mensaje.objects.filter(pk=mensaje.pk).update(enviando_desde=None, proximo_intento=None)
    avanzar(mensaje, EstadoEntrega.FALLIDO, error=resultado.error)


def _aplicar_acuses_adelantados(mensaje: Mensaje) -> None:
    acuses = AcuseAdelantado.objects.filter(bandeja_id=mensaje.bandeja_id, id_externo=mensaje.id_externo)
    for acuse in sorted(acuses, key=lambda a: ORDEN.get(a.estado, 0)):
        avanzar(mensaje, acuse.estado, error=acuse.error)
    acuses.delete()


def programar_adjuntos(mensaje_id: int) -> None:
    from . import tareas

    colas.despachar(tareas.encolar_adjuntos, mensaje_id, en_el_momento=partial(descargar_adjuntos, mensaje_id))


def descargar_adjuntos(mensaje_id: int) -> None:
    pendientes = AdjuntoDeMensaje.objects.filter(mensaje_id=mensaje_id, estado=EstadoAdjunto.PENDIENTE)
    for fila in pendientes.select_related("mensaje__bandeja", "mensaje__conversacion"):
        descargar_uno(fila)


def _nombre_de(fila: AdjuntoDeMensaje) -> str:
    if fila.nombre:
        return fila.nombre
    propia = firmas.extension_de_mime(fila.mime)
    extension = f".{propia}" if propia else mimetypes.guess_extension(fila.mime.split(";")[0].strip()) or ""
    return f"adjunto-{fila.pk}{extension}"


def descargar_uno(fila: AdjuntoDeMensaje) -> None:
    """Baja un medio y lo guarda en `adjuntos`, que revisa extensión y contenido: un archivo rechazado queda visible con
    su motivo, no se reintenta. Una falla de red sí, hasta BANDEJA_ADJUNTO_INTENTOS."""
    fila.intentos += 1
    try:
        contenido = canales.de_bandeja(fila.mensaje.bandeja).descargar_adjunto(fila)
        guardado = adjuntos.subir(fila.mensaje, ContentFile(contenido, name=_nombre_de(fila)))
        fila.adjunto, fila.estado, fila.error, fila.mime = guardado, EstadoAdjunto.LISTO, "", guardado.mime[:100]
    except ValidationError as error:
        fila.estado, fila.error = EstadoAdjunto.RECHAZADO, "; ".join(error.messages)[:2000]
    except Exception as error:
        log.exception("No se pudo descargar el adjunto %s", fila.pk)
        fila.error = str(error)[:2000]
        if fila.intentos >= int(ajuste("BANDEJA_ADJUNTO_INTENTOS", 5)):
            fila.estado = EstadoAdjunto.FALLIDO
    fila.save(update_fields=["adjunto", "estado", "error", "mime", "intentos"])
    Cambio.anotar(fila.mensaje.conversacion, "adjunto")
