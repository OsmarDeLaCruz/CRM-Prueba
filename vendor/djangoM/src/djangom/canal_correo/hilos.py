"""A qué conversación va un correo. Un error aquí le enseña la plática de una persona a otra, y un error de más abre una
conversación de sobra: ante la duda, conversación nueva. Toda búsqueda se limita a las de la misma identidad, y es lo que
detiene a quien cita un Message-ID ajeno. Un correo sin autenticar tiene otra identidad que el dueño de su dirección
(`cabeceras.identidad_sin_autenticar`): aunque cite su hilo, se queda en una conversación en revisión. Lo que una persona ligó
también (`cabeceras.identidad_ligada`): ahí no entra ningún correo, ni autenticado, porque lo pudo escribir quien falsificó."""

from datetime import timedelta

from django.db.models import Q
from django.utils import timezone

from djangom.bandeja.models import Mensaje
from djangom.conf import ajuste

from .cabeceras import PREFIJO_LIGADA, es_respuesta, llave_asunto
from .models import CorreoDeMensaje


def _hilos_del_remitente(bandeja, remitente: str, ids_externos) -> dict[str, str]:
    filas = Mensaje.objects.filter(
        bandeja=bandeja, id_externo__in=ids_externos, conversacion__identidad__id_externo=remitente
    )
    return dict(filas.values_list("id_externo", "conversacion__hilo_externo"))


def _filas_citadas(bandeja, citados: list[str]) -> list:
    filas = CorreoDeMensaje.objects.filter(
        Q(message_id__in=citados) | Q(message_id_proveedor__in=citados), bandeja=bandeja
    )
    return list(filas.only("id_externo", "message_id", "message_id_proveedor"))


def _primero_citado(citados: list[str], filas: list, valores: dict):
    for citado in citados:
        for fila in filas:
            if citado in (fila.message_id, fila.message_id_proveedor) and fila.id_externo in valores:
                return valores[fila.id_externo]
    return None


def _por_cabeceras(bandeja, remitente: str, citados: list[str]) -> str | None:
    filas = _filas_citadas(bandeja, citados)
    return _primero_citado(citados, filas, _hilos_del_remitente(bandeja, remitente, [f.id_externo for f in filas]))


def _por_asunto(bandeja, remitente: str, asunto: str) -> str | None:
    llave = llave_asunto(asunto)
    if not llave or not es_respuesta(asunto):
        return None
    corte = timezone.now() - timedelta(days=int(ajuste("CORREO_HILO_ASUNTO_DIAS", 14)))
    externos = CorreoDeMensaje.objects.filter(bandeja=bandeja, asunto_llave=llave, creado__gte=corte)
    hilos = set(_hilos_del_remitente(bandeja, remitente, externos.values_list("id_externo", flat=True)).values())
    return hilos.pop() if len(hilos) == 1 else None


def conversacion_citada(bandeja, direccion: str, citados: list[str]) -> int | None:
    """La conversación de `direccion` que un correo sin autenticar dice continuar: del dueño, o una que una persona ligó. Es
    solo una pista para quien revisa: la cita la escribe el remitente."""
    if not citados:
        return None
    filas = _filas_citadas(bandeja, citados)
    de_la_direccion = Q(conversacion__identidad__id_externo=direccion) | Q(
        conversacion__identidad__id_externo__startswith=PREFIJO_LIGADA, conversacion__identidad__correo=direccion
    )
    mensajes = Mensaje.objects.filter(de_la_direccion, bandeja=bandeja, id_externo__in=[f.id_externo for f in filas])
    return _primero_citado(citados, filas, dict(mensajes.values_list("id_externo", "conversacion_id")))


def resolver(bandeja, remitente: str, *, citados: list[str], asunto: str) -> str | None:
    """El `hilo_externo` de la conversación existente, o None si va en una nueva. `citados`: In-Reply-To y luego References
    del más reciente al más viejo. Si cita algo y nada se conoce, el asunto ya no se consulta: es la respuesta a otra cosa."""
    if citados:
        return _por_cabeceras(bandeja, remitente, citados)
    return _por_asunto(bandeja, remitente, asunto)
