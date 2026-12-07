"""Quién es quién en WhatsApp. La llave es el BSUID, que llega siempre; el teléfono puede faltar. Una identidad nacida con
teléfono (el escribirle primero, o un webhook anterior a los BSUID) se muda a su BSUID la primera vez que llegan juntos,
para que siga siendo la misma conversación."""

import logging
import re

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db.models import Q

from djangom.acciones.models import Evento
from djangom.bandeja.models import Cambio, IdentidadDeCanal
from djangom.texto import telefono_con_pais

log = logging.getLogger(__name__)

BSUID = re.compile(r"^[A-Z]{2}\.[A-Za-z0-9.]{1,140}$")
EVENTO_CAMBIO = "canal_whatsapp.identidad_cambiada"


def es_bsuid(valor: str) -> bool:
    return bool(BSUID.fullmatch(valor or ""))


def formas_de_telefono(telefono: str) -> set[str]:
    """Cómo pudo guardarse el número. En México, 521 y 52 son el mismo celular."""
    digitos = re.sub(r"\D", "", telefono or "")
    formas = {digitos, f"+{digitos}"} if digitos else set()
    normal = telefono_con_pais(digitos) if digitos else ""
    if normal:
        formas |= {normal, f"+{normal}"}
    return formas


def _una_por_telefono(bandeja, telefono: str, *, incluir_bsuid: bool) -> IdentidadDeCanal | None:
    """La identidad de ese teléfono, si es exactamente una: con dos o más no se adivina. Un número reciclado es de otra
    persona, así que al llegar con BSUID solo cuentan las identidades que aún no tienen uno."""
    formas = formas_de_telefono(telefono)
    if not formas:
        return None
    filtro = Q(id_externo__in=formas)
    normal = telefono_con_pais(telefono)
    if normal:
        filtro |= Q(telefono=normal)
    filas = [f for f in IdentidadDeCanal.objects.filter(filtro, bandeja=bandeja)[:3] if incluir_bsuid or not es_bsuid(f.id_externo)]
    return filas[0] if len(filas) == 1 else None


def resolver(bandeja, user_id: str, wa_id: str) -> str:
    """El `id_externo` de quien manda. Corre en la transacción del evento: repetirlo no cambia nada."""
    if not user_id:
        previa = _una_por_telefono(bandeja, wa_id, incluir_bsuid=True)
        return previa.id_externo if previa else wa_id
    if not IdentidadDeCanal.objects.filter(bandeja=bandeja, id_externo=user_id).exists():
        previa = _una_por_telefono(bandeja, wa_id, incluir_bsuid=False)
        if previa is not None:
            previa.id_externo = user_id
            previa.save(update_fields=["id_externo"])
    return user_id


def destino_de(bandeja, destino: str, campo: str = "destino") -> str:
    """El `id_externo` para escribirle primero a alguien: su BSUID, la identidad ya conocida por ese teléfono o «+dígitos»,
    una de las formas que `resolver` reconoce cuando contesta."""
    destino = (destino or "").strip()
    if es_bsuid(destino):
        return destino
    digitos = re.sub(r"\D", "", destino)
    # E.164: hasta 15 dígitos y empieza con el código de país, que nunca es 0.
    if not 8 <= len(digitos) <= 15 or digitos.startswith("0"):
        raise ValidationError({campo: "Debe ser un teléfono con código de país (8 a 15 dígitos) o un BSUID."})
    return destino_existente(bandeja, digitos) or f"+{digitos}"


def destino_existente(bandeja, telefono: str) -> str:
    """El `id_externo` de una identidad ya conocida por ese teléfono, para no abrirle otra conversación."""
    previa = _una_por_telefono(bandeja, telefono, incluir_bsuid=True)
    return previa.id_externo if previa else ""


def aplicar_cambio(bandeja, sistema: dict, de: str) -> None:
    """Un mensaje de sistema: la persona cambió de número o de BSUID. Sigue siendo ella: misma identidad y conversación.

    shortcut: si ya llegó un mensaje con el BSUID nuevo antes que este aviso, hay dos identidades y no se fusionan; se
    anota. Fusionarlas exige mover conversaciones ajenas al evento; mejorar cuando pase en un caso real."""
    nuevo, previo, wa_id = sistema.get("user_id") or "", sistema.get("previous_user_id") or "", sistema.get("wa_id") or ""
    fila = IdentidadDeCanal.objects.filter(bandeja=bandeja, id_externo=previo).first() if previo else None
    if fila is None and de:
        fila = _una_por_telefono(bandeja, de, incluir_bsuid=True)
    if fila is None:
        return
    campos = []
    if nuevo and nuevo != fila.id_externo:
        if IdentidadDeCanal.objects.filter(bandeja=bandeja, id_externo=nuevo).exists():
            log.warning("WhatsApp: el BSUID nuevo de la identidad %s ya tiene otra identidad; no se fusionan", fila.pk)
        else:
            fila.id_externo = nuevo
            campos.append("id_externo")
    telefono = telefono_con_pais(wa_id) if wa_id else ""
    if telefono and telefono != fila.telefono:
        fila.telefono = telefono[:20]
        campos.append("telefono")
    if not campos:
        return
    fila.save(update_fields=campos)
    Evento.objects.create(
        nombre=EVENTO_CAMBIO, content_type=ContentType.objects.get_for_model(IdentidadDeCanal), object_id=str(fila.pk),
        datos={"accion": None, "contaminado": True, "salida": {"bandeja": bandeja.pk, "identidad": fila.pk,
                                                               "tipo": sistema.get("type") or ""}},
    )  # fmt: skip
    for conversacion in fila.conversaciones.all():
        Cambio.anotar(conversacion, "identidad")
