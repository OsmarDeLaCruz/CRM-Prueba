"""Plantillas: la copia local, cómo se mantiene al día y cómo se arma un envío con variables."""

import logging
import re
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from djangom.bandeja.models import Bandeja
from djangom.conf import ajuste
from djangom.meta import graph, tokens

from .models import APROBADA, PlantillaWhatsapp

log = logging.getLogger(__name__)

SLUG = "whatsapp"
ELIMINADA = "DELETED"
# Solo los campos que `templates/template-management` muestra: uno que Graph no reconozca tumba la lista entera. La calidad
# y el motivo de rechazo llegan por webhook.
CAMPOS = "id,name,language,status,category,parameter_format,components"
VARIABLE = re.compile(r"\{\{\s*(\w+)\s*\}\}")
# Un evento que no dice a qué estado queda se trae de Meta: UNARCHIVED «restaura el estado previo».
EVENTOS_A_ESTADO = {"REINSTATED": APROBADA}
EVENTOS_CON_ESTADO = {APROBADA, "REJECTED", "PAUSED", "DISABLED", "FLAGGED", "IN_APPEAL", "PENDING", "ARCHIVED",
                      ELIMINADA, "PENDING_DELETION", "LOCKED"}  # fmt: skip


def _idioma(valor: str) -> str:
    """El webhook dice «en-US»; la lista y el envío, «en_US». Sin esto, una misma plantilla serían dos filas."""
    return (valor or "").replace("-", "_")


def _cuenta_y_waba(bandeja):
    return tokens.cuenta_de(bandeja.credencial), str(bandeja.config.get("waba_id") or "")


def sincronizar(bandeja) -> dict:
    """Trae la lista completa de Meta. Lo que ya no aparece queda eliminado, y solo si la lista se leyó entera: una
    llamada a medias no debe apagar plantillas buenas."""
    cuenta, waba = _cuenta_y_waba(bandeja)
    if not waba:
        raise ValidationError("La bandeja no tiene `waba_id`.")
    filas = list(tokens.graph_de(cuenta).paginas(f"{waba}/message_templates", params={"fields": CAMPOS, "limit": 100}))
    ahora = timezone.now()
    vistas = set()
    with transaction.atomic():
        for fila in filas:
            idioma = _idioma(fila.get("language"))
            vistas.add((fila.get("name"), idioma))
            PlantillaWhatsapp.objects.update_or_create(
                waba_id=waba, nombre=fila.get("name") or "", idioma=idioma,
                defaults={
                    "id_externo": str(fila.get("id") or ""), "estado": fila.get("status") or "",
                    "categoria": fila.get("category") or "",
                    "formato_parametros": (fila.get("parameter_format") or "").upper(),
                    "componentes": fila.get("components") or [], "sincronizada_en": ahora,
                },
            )  # fmt: skip
        eliminadas = 0
        for local in PlantillaWhatsapp.objects.filter(waba_id=waba).exclude(estado=ELIMINADA):
            if (local.nombre, local.idioma) not in vistas:
                PlantillaWhatsapp.objects.filter(pk=local.pk).update(estado=ELIMINADA, sincronizada_en=ahora)
                eliminadas += 1
    return {"traidas": len(filas), "eliminadas": eliminadas}


def _fila_de_evento(waba: str, valor: dict) -> PlantillaWhatsapp | None:
    nombre, idioma = valor.get("message_template_name") or "", _idioma(valor.get("message_template_language"))
    if not nombre or not idioma:
        log.warning("WhatsApp: evento de plantilla sin nombre o idioma en la WABA %s", waba)
        return None
    fila, _ = PlantillaWhatsapp.objects.get_or_create(
        waba_id=waba, nombre=nombre, idioma=idioma, defaults={"id_externo": str(valor.get("message_template_id") or "")}
    )
    return fila


def aplicar_estado(waba: str, valor: dict) -> None:
    fila = _fila_de_evento(waba, valor)
    if fila is None:
        return
    evento = str(valor.get("event") or "").upper()
    if evento in EVENTOS_A_ESTADO or evento in EVENTOS_CON_ESTADO:
        fila.estado = EVENTOS_A_ESTADO.get(evento, evento)
    else:
        # Sin estado seguro no se puede usar: la siguiente sincronización dice cómo quedó.
        fila.estado, fila.sincronizada_en = evento, None
    motivo = valor.get("reason")
    fila.motivo = "" if motivo in (None, "NONE") else str(motivo)
    fila.categoria = valor.get("message_template_category") or fila.categoria
    fila.save(update_fields=["estado", "motivo", "categoria", "sincronizada_en"])


def aplicar_calidad(waba: str, valor: dict) -> None:
    fila = _fila_de_evento(waba, valor)
    if fila is None:
        return
    fila.calidad = valor.get("new_quality_score") or fila.calidad
    fila.save(update_fields=["calidad"])


def aplicar_categoria(waba: str, valor: dict) -> None:
    fila = _fila_de_evento(waba, valor)
    if fila is None:
        return
    fila.categoria = valor.get("new_category") or fila.categoria
    fila.save(update_fields=["categoria"])


def _waba_de(bandeja) -> str:
    return str(bandeja.config.get("waba_id") or "")


def elegir(bandeja, nombre: str, idioma: str = "") -> PlantillaWhatsapp:
    """La plantilla aprobada. Sin idioma, solo si hay una: elegir por el usuario un idioma equivocado no se nota."""
    aprobadas = PlantillaWhatsapp.objects.filter(waba_id=_waba_de(bandeja), nombre=nombre, estado=APROBADA)
    if idioma:
        aprobadas = aprobadas.filter(idioma=_idioma(idioma))
    filas = list(aprobadas[:2])
    if not filas:
        raise ValidationError({"plantilla": f"No hay una plantilla aprobada «{nombre}». Sincroniza si es nueva."})
    if len(filas) > 1:
        raise ValidationError({"idioma": f"«{nombre}» existe en varios idiomas: indica cuál."})
    return filas[0]


def _componente(fila: PlantillaWhatsapp, tipo: str) -> dict:
    for componente in fila.componentes or []:
        if str(componente.get("type") or "").upper() == tipo:
            return componente
    return {}


def variables_de(fila: PlantillaWhatsapp) -> dict:
    """Lo que pide: {"cuerpo": [...], "encabezado": [...]}, en el orden del texto y sin repetir."""
    salida = {}
    for clave, tipo in (("encabezado", "HEADER"), ("cuerpo", "BODY")):
        texto = _componente(fila, tipo).get("text") or ""
        nombres = list(dict.fromkeys(VARIABLE.findall(texto)))
        salida[clave] = sorted(nombres, key=int) if all(n.isdigit() for n in nombres) else nombres
    return salida


def _rechazar_lo_que_no_se_arma(fila: PlantillaWhatsapp) -> None:
    """shortcut: encabezados con medio y botones con parámetros no se arman; se rechazan aquí con su motivo en vez de que
    Meta conteste 132000. Mejorar cuando un cliente tenga una plantilla así."""
    encabezado = _componente(fila, "HEADER")
    if encabezado and str(encabezado.get("format") or "TEXT").upper() != "TEXT":
        raise ValidationError({"plantilla": f"«{fila.nombre}» lleva encabezado con medio: aún no se puede enviar."})
    for boton in _componente(fila, "BUTTONS").get("buttons") or []:
        if VARIABLE.search(str(boton.get("url") or "")) or str(boton.get("type") or "").upper() in ("OTP", "COPY_CODE", "FLOW"):
            raise ValidationError({"plantilla": f"«{fila.nombre}» lleva botones con parámetros: aún no se puede enviar."})


def _parametros(fila: PlantillaWhatsapp, nombres: list, valores: dict, donde: str) -> list:
    faltan = [n for n in nombres if not str(valores.get(n, "")).strip()]
    sobran = sorted(str(k) for k in valores if k not in nombres)
    if faltan or sobran:
        detalle = "; ".join(filter(None, [f"faltan {', '.join(faltan)}" if faltan else "",
                                          f"sobran {', '.join(sobran)}" if sobran else ""]))  # fmt: skip
        raise ValidationError({"variables": f"«{fila.nombre}», {donde}: {detalle}."})
    nombradas = fila.formato_parametros == "NAMED"
    return [
        {"type": "text", **({"parameter_name": n} if nombradas else {}), "text": str(valores[n])} for n in nombres
    ]  # fmt: skip


def armar(fila: PlantillaWhatsapp, variables: dict | None) -> tuple[dict, str]:
    """(objeto `template` del envío, texto para el historial). `variables`: las del cuerpo por nombre o por posición
    («1», «2»), y si el encabezado pide, {"encabezado": {...}} adentro. ValidationError si no cuadran con la plantilla."""
    _rechazar_lo_que_no_se_arma(fila)
    variables = dict(variables or {})
    del_encabezado = variables.pop("encabezado", None) or {}
    pide = variables_de(fila)
    componentes = []
    if pide["encabezado"] or del_encabezado:
        componentes.append({"type": "header", "parameters": _parametros(fila, pide["encabezado"], del_encabezado, "encabezado")})
    if pide["cuerpo"] or variables:
        componentes.append({"type": "body", "parameters": _parametros(fila, pide["cuerpo"], variables, "cuerpo")})
    plantilla = {"name": fila.nombre, "language": {"code": fila.idioma}}
    if componentes:
        plantilla["components"] = componentes
    texto = VARIABLE.sub(lambda m: str(variables.get(m.group(1), m.group(0))), _componente(fila, "BODY").get("text") or "")
    return plantilla, texto or fila.nombre


def resumen(fila: PlantillaWhatsapp) -> dict:
    return {
        "id": fila.pk, "nombre": fila.nombre, "idioma": fila.idioma, "categoria": fila.categoria, "estado": fila.estado,
        "calidad": fila.calidad, "motivo": fila.motivo, "variables": variables_de(fila),
        "texto": _componente(fila, "BODY").get("text") or "",
    }  # fmt: skip


def de_bandeja(bandeja):
    return PlantillaWhatsapp.objects.filter(waba_id=_waba_de(bandeja))


def barrer() -> dict:
    """Cada WABA se sincroniza cuando le toca, o antes si un webhook avisó de algo que no se tiene completo. Un evento
    desordenado también se corrige aquí, porque Meta no garantiza el orden."""
    limite = timezone.now() - timedelta(hours=int(ajuste("CANAL_WHATSAPP_PLANTILLAS_HORAS", 6)))
    resumen_barrido = {"sincronizadas": 0, "fallidas": 0}
    vistas = set()
    for bandeja in Bandeja.objects.filter(canal=SLUG, activa=True):
        waba = _waba_de(bandeja)
        if not waba or waba in vistas:
            continue
        vistas.add(waba)
        filas = PlantillaWhatsapp.objects.filter(waba_id=waba)
        reciente = filas.filter(sincronizada_en__gte=limite).exists()
        if reciente and not filas.filter(sincronizada_en__isnull=True).exists():
            continue
        try:
            sincronizar(bandeja)
            resumen_barrido["sincronizadas"] += 1
        except graph.TokenInvalido as error:
            tokens.marcar_invalido(tokens.cuenta_de(bandeja.credencial), error)
            resumen_barrido["fallidas"] += 1
        except (graph.ErrorGraph, tokens.CuentaDesconocida, tokens.LlaveInvalida) as error:
            log.warning("WhatsApp: no se pudieron sincronizar las plantillas de la bandeja %s: %s", bandeja.pk, error)
            resumen_barrido["fallidas"] += 1
    return resumen_barrido
