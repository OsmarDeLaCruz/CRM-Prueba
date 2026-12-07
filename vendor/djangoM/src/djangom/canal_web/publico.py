"""Lo que hace un visitante anónimo, ya con el origen y la ficha revisados. Son del visitante, no de un usuario del CRM:
por eso no son acciones. Un agente lee y contesta estas conversaciones con las acciones de `bandeja`.

Todo cuelga del id que dice la ficha: ninguna función recibe un id de conversación."""

import re
import uuid

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import transaction
from django.db.models import Q

from djangom.adjuntos import servicios as adjuntos
from djangom.adjuntos.models import Adjunto
from djangom.bandeja import canales, entrada, salida
from djangom.bandeja.models import (
    AdjuntoDeMensaje,
    Bandeja,
    Cambio,
    Conversacion,
    Direccion,
    EstadoAdjunto,
    EstadoEntrega,
    IdentidadDeCanal,
    Mensaje,
    TipoMensaje,
    base,
)
from djangom.conf import ajuste

from .canal import MAX_CARACTERES
from .models import VisitanteWeb

EXTENSIONES = ["pdf", "jpg", "jpeg", "png", "webp", "gif"]
LOTE = 100
_CLAVE = re.compile(r"[A-Za-z0-9_-]{8,64}")
# Se conservan salto de línea y tabulador; lo demás de control solo sirve para esconder texto.
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def max_caracteres() -> int:
    return min(int(ajuste("CANAL_WEB_MAX_CARACTERES", MAX_CARACTERES)), MAX_CARACTERES)


def max_bytes_archivo() -> int:
    return int(ajuste("CANAL_WEB_ADJUNTO_MAX_MB", 5) * 1024 * 1024)


def extensiones() -> list[str]:
    """Las de CANAL_WEB_EXTENSIONES que `djangom.adjuntos` también admite: esto solo angosta lo global."""
    globales = adjuntos.extensiones_permitidas()
    return [e for e in ajuste("CANAL_WEB_EXTENSIONES", EXTENSIONES) if e in globales]


def adjuntos_encendidos(bandeja: Bandeja) -> bool:
    return (bandeja.config or {}).get("adjuntos") is True


def opciones(bandeja: Bandeja) -> dict:
    encendidos = adjuntos_encendidos(bandeja)
    return {
        "max_caracteres": max_caracteres(), "sondeo_segundos": int(ajuste("CANAL_WEB_SONDEO_SEGUNDOS", 4)),
        "adjuntos": encendidos, "extensiones": extensiones() if encendidos else [],
        "max_bytes_archivo": max_bytes_archivo() if encendidos else 0,
    }  # fmt: skip


def revocado(bandeja: Bandeja, visitante: str) -> bool:
    return VisitanteWeb.objects.filter(
        identidad__bandeja=bandeja, identidad__id_externo=visitante, revocado_en__isnull=False
    ).exists()


def _limpiar_texto(texto: str) -> str:
    texto = _CONTROL.sub("", texto).strip()
    if len(texto) > max_caracteres():
        raise ValidationError(f"El mensaje pasa de {max_caracteres()} caracteres.", code="tamano")
    return texto


def _limpiar_correo(correo: str) -> str:
    correo = correo.strip()
    if correo:
        validate_email(correo)
    return correo


def _id_mensaje(visitante: str, clave: str) -> str:
    """La clave la manda el cliente para no duplicar al reintentar. Lleva el id del visitante delante, porque el id externo
    es único por bandeja: sin él, un visitante podría ocupar de antemano las claves de otro."""
    clave = clave or uuid.uuid4().hex
    if not _CLAVE.fullmatch(clave):
        raise ValidationError("Clave de mensaje inválida.", code="clave")
    return f"w:{visitante}:{clave}"


def _visitante(bandeja: Bandeja, visitante: str, origen: str) -> VisitanteWeb:
    """La identidad se crea aquí y no en `entrada.aplicar_entrante`, que al crearla llama a `entrada.empatar`, también
    con un BANDEJA_EMPATAR del proyecto. Existiendo ya, y sin correo en el entrante, no empata nunca."""
    identidad, _ = IdentidadDeCanal.objects.get_or_create(bandeja=bandeja, id_externo=visitante)
    fila, _ = VisitanteWeb.objects.get_or_create(identidad=identidad, defaults={"origen": origen[:255]})
    return fila


def _declarar_correo(fila: VisitanteWeb, correo: str, conversacion: Conversacion) -> None:
    if not correo or correo == fila.correo_declarado:
        return
    fila.correo_declarado = correo
    fila.save(update_fields=["correo_declarado"])
    Mensaje.objects.create(
        bandeja_id=conversacion.bandeja_id, conversacion=conversacion, direccion=Direccion.SISTEMA, contaminado=True,
        cuerpo=f"El visitante dice que su correo es {correo}. Sin verificar.",
    )  # fmt: skip


def _entrante(bandeja: Bandeja, visitante: str, id_externo: str, tipo: str, texto: str) -> Mensaje | None:
    return entrada.aplicar_entrante(bandeja, canales.EntranteNormalizado(
        id_externo=id_externo, id_identidad=visitante, tipo=tipo, cuerpo=texto,
    ))  # fmt: skip


def enviar(bandeja: Bandeja, visitante: str, *, texto: str, correo: str = "", clave: str = "", origen: str = "") -> Mensaje:
    """El mensaje del visitante. Un reintento con la misma `clave` devuelve el que ya estaba."""
    texto, correo = _limpiar_texto(texto), _limpiar_correo(correo)
    if not texto:
        raise ValidationError("Escribe un mensaje.", code="vacio")
    id_externo = _id_mensaje(visitante, clave)
    with transaction.atomic(using=base()):
        fila = _visitante(bandeja, visitante, origen)
        mensaje = _entrante(bandeja, visitante, id_externo, TipoMensaje.TEXTO, texto)
        if mensaje is None:
            return Mensaje.objects.get(bandeja=bandeja, id_externo=id_externo)
        _declarar_correo(fila, correo, mensaje.conversacion)
    return mensaje


def subir(bandeja: Bandeja, visitante: str, archivo, *, texto: str = "", clave: str = "", origen: str = "") -> Mensaje:
    """Un archivo del visitante, con los validadores de `adjuntos` y los límites de este canal. El archivo llega aquí; la
    fila nace lista, sin URL, para que `salida.descargar_adjuntos` nunca tenga nada que bajar."""
    texto = _limpiar_texto(texto)
    id_externo = _id_mensaje(visitante, clave)
    if (archivo.size or 0) > max_bytes_archivo():
        raise ValidationError(f"El archivo pesa más de {ajuste('CANAL_WEB_ADJUNTO_MAX_MB', 5)} MB.", code="tamano")
    revisado = adjuntos.revisar(archivo)
    if revisado.extension not in extensiones():
        raise ValidationError(f"Se aceptan {', '.join(extensiones())}.", code="extension")
    with transaction.atomic(using=base()):
        _visitante(bandeja, visitante, origen)
        mensaje = _entrante(bandeja, visitante, id_externo, salida.tipo_de_mime(revisado.mime), texto)
        if mensaje is None:
            return Mensaje.objects.get(bandeja=bandeja, id_externo=id_externo)
        guardado = adjuntos.subir(mensaje, archivo)
        AdjuntoDeMensaje.objects.create(mensaje=mensaje, adjunto=guardado, nombre=guardado.nombre, mime=guardado.mime[:100],
                                        estado=EstadoAdjunto.LISTO)  # fmt: skip
        Cambio.anotar(mensaje.conversacion, "adjunto")
    return mensaje


def conversacion_de(bandeja: Bandeja, visitante: str) -> Conversacion | None:
    return Conversacion.objects.filter(bandeja=bandeja, identidad__id_externo=visitante, hilo_externo="").first()


def visibles(conversacion: Conversacion):
    """Lo único que un visitante puede ver de su conversación. Es lista de permitidos: una dirección nueva queda fuera."""
    entrante = Q(direccion=Direccion.ENTRANTE)
    saliente = Q(direccion=Direccion.SALIENTE) & ~Q(estado=EstadoEntrega.FALLIDO)
    return conversacion.mensajes.filter(entrante | saliente)


def _archivos_de(mensajes: list[Mensaje]) -> dict[str, list[Adjunto]]:
    """Por `djangom.adjuntos`, no por AdjuntoDeMensaje: lo que manda un agente solo queda ahí."""
    if not mensajes:
        return {}
    tipo = ContentType.objects.get_for_model(Mensaje)
    filas = Adjunto.objects.filter(content_type=tipo, object_id__in=[str(m.pk) for m in mensajes], actual=True,
                                   archivado=False).order_by("pk")  # fmt: skip
    por_mensaje: dict[str, list[Adjunto]] = {}
    for fila in filas:
        por_mensaje.setdefault(fila.object_id, []).append(fila)
    return por_mensaje


def _autor(m: Mensaje) -> str:
    if m.direccion == Direccion.ENTRANTE:
        return "visitante"
    return "bot" if m.por_bot else "equipo"


def a_publico(m: Mensaje, archivos: list[Adjunto] | None = None) -> dict:
    """Solo esto sale: ni quién del equipo contestó, ni ids externos, ni errores, ni el contacto ligado."""
    if archivos is None:
        archivos = _archivos_de([m]).get(str(m.pk), [])
    return {
        "id": m.pk, "de": _autor(m), "tipo": m.tipo, "cuerpo": m.cuerpo, "momento": m.momento.isoformat(),
        "archivos": [{"id": a.pk, "nombre": a.nombre, "mime": a.mime} for a in archivos],
    }  # fmt: skip


def leer(bandeja: Bandeja, visitante: str, desde: int = 0) -> list[dict]:
    """Los mensajes después de `desde`, en orden.

    shortcut: en Postgres un `pk` menor puede confirmarse después que uno mayor y saltarse el cursor, como en
    `bandeja.Cambio`; se recupera al volver a abrir el widget. Cuando importe, releer con un margen."""
    conversacion = conversacion_de(bandeja, visitante)
    if conversacion is None:
        return []
    filas = list(visibles(conversacion).filter(pk__gt=desde).order_by("pk")[:LOTE])
    archivos = _archivos_de(filas)
    return [a_publico(m, archivos.get(str(m.pk), [])) for m in filas]


def archivo_de(bandeja: Bandeja, visitante: str, pk: int) -> Adjunto | None:
    """El archivo, si cuelga de un mensaje que este visitante puede ver."""
    conversacion = conversacion_de(bandeja, visitante)
    if conversacion is None:
        return None
    fila = Adjunto.objects.filter(pk=pk, content_type=ContentType.objects.get_for_model(Mensaje), actual=True,
                                  archivado=False).first()  # fmt: skip
    if fila is None or not fila.object_id.isdecimal():
        return None
    return fila if visibles(conversacion).filter(pk=int(fila.object_id)).exists() else None
