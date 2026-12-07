"""Plantillas utility: la copia local y cómo se arma un envío. Se mantiene al día por barrido: la aprobación tarda segundos y
la forma del webhook `messenger_template_status_update` no está en las páginas leídas.

shortcut: `armar` repite ~40 líneas de `canal_whatsapp.plantillas`, porque importar de allá obliga a instalar WhatsApp.
Mejorar moviendo lo común a `djangom.meta` cuando un tercer canal lo necesite."""

import logging
import re
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from djangom.bandeja.models import Bandeja
from djangom.conf import ajuste
from djangom.meta import graph, tokens

from .models import APROBADA, UTILITY, PlantillaMessenger

log = logging.getLogger(__name__)

SLUG = "messenger"
ELIMINADA = "DELETED"
VARIABLE = re.compile(r"\{\{\s*(\w+)\s*\}\}")


def pagina_de(bandeja) -> str:
    return str(bandeja.config.get("page_id") or "")


def _componentes(fila: dict) -> list:
    """La lista de una Página puede traer `components`, o bien `body` y `buttons` sueltos, como su ejemplo oficial."""
    if fila.get("components"):
        return fila["components"]
    plano = [{"type": "BODY", "text": fila["body"]}] if fila.get("body") else []
    return [*plano, {"type": "BUTTONS", "buttons": fila["buttons"]}] if fila.get("buttons") else plano


def sincronizar(bandeja) -> dict:
    """Trae la lista completa. Lo que ya no aparece queda eliminado, solo si se leyó entera. Sin `fields`: uno que Graph no
    reconozca tumba la lista."""
    pagina = pagina_de(bandeja)
    if not pagina:
        raise ValidationError("La bandeja no tiene `page_id`.")
    cuenta = tokens.cuenta_de(bandeja.credencial)
    filas = list(tokens.graph_de(cuenta).paginas(f"{pagina}/message_templates", params={"limit": 100}))
    ahora, vistas = timezone.now(), set()
    with transaction.atomic():
        for fila in filas:
            nombre, idioma = fila.get("name") or "", str(fila.get("language") or "")
            vistas.add((nombre, idioma))
            PlantillaMessenger.objects.update_or_create(
                page_id=pagina, nombre=nombre, idioma=idioma,
                defaults={
                    "id_externo": str(fila.get("id") or ""), "estado": fila.get("status") or APROBADA,
                    "categoria": fila.get("category") or "", "componentes": _componentes(fila),
                    "formato_parametros": (fila.get("parameter_format") or "").upper(), "sincronizada_en": ahora,
                },
            )  # fmt: skip
        eliminadas = 0
        for local in PlantillaMessenger.objects.filter(page_id=pagina).exclude(estado=ELIMINADA):
            if (local.nombre, local.idioma) not in vistas:
                PlantillaMessenger.objects.filter(pk=local.pk).update(estado=ELIMINADA, sincronizada_en=ahora)
                eliminadas += 1
    return {"traidas": len(filas), "eliminadas": eliminadas}


def de_bandeja(bandeja):
    return PlantillaMessenger.objects.filter(page_id=pagina_de(bandeja))


def enviables(bandeja):
    return de_bandeja(bandeja).filter(estado=APROBADA, categoria=UTILITY)


def elegir(bandeja, nombre: str, idioma: str = "") -> PlantillaMessenger:
    filas = enviables(bandeja).filter(nombre=nombre)
    if idioma:
        filas = filas.filter(idioma=idioma)
    filas = list(filas[:2])
    if not filas:
        raise ValidationError({"plantilla": f"No hay una plantilla utility aprobada «{nombre}». Sincroniza si es nueva."})
    if len(filas) > 1:
        raise ValidationError({"idioma": f"«{nombre}» existe en varios idiomas: indica cuál."})
    return filas[0]


def _componente(fila: PlantillaMessenger, tipo: str) -> dict:
    for componente in fila.componentes or []:
        if str(componente.get("type") or "").upper() == tipo:
            return componente
    return {}


def variables_de(fila: PlantillaMessenger) -> dict:
    salida = {}
    for clave, tipo in (("encabezado", "HEADER"), ("cuerpo", "BODY")):
        nombres = list(dict.fromkeys(VARIABLE.findall(_componente(fila, tipo).get("text") or "")))
        salida[clave] = sorted(nombres, key=int) if all(n.isdigit() for n in nombres) else nombres
    return salida


def _parametros(fila: PlantillaMessenger, nombres: list, valores: dict, donde: str) -> list:
    faltan = [n for n in nombres if not str(valores.get(n, "")).strip()]
    sobran = sorted(str(k) for k in valores if k not in nombres)
    if faltan or sobran:
        detalle = "; ".join(filter(None, [f"faltan {', '.join(faltan)}" if faltan else "",
                                          f"sobran {', '.join(sobran)}" if sobran else ""]))  # fmt: skip
        raise ValidationError({"variables": f"«{fila.nombre}», {donde}: {detalle}."})
    nombradas = fila.formato_parametros == "NAMED"
    return [{"type": "text", **({"parameter_name": n} if nombradas else {}), "text": str(valores[n])} for n in nombres]


def armar(fila: PlantillaMessenger, variables: dict | None) -> tuple[dict, str]:
    """(objeto `template` del envío, texto para el historial).

    shortcut: encabezado con imagen y botones con parámetros se rechazan con su motivo. Mejorar cuando un cliente los use."""
    encabezado = _componente(fila, "HEADER")
    if encabezado and str(encabezado.get("format") or "TEXT").upper() != "TEXT":
        raise ValidationError({"plantilla": f"«{fila.nombre}» lleva encabezado con medio: aún no se puede enviar."})
    for boton in _componente(fila, "BUTTONS").get("buttons") or []:
        if VARIABLE.search(str(boton.get("url") or "")) or str(boton.get("type") or "").upper() == "POSTBACK":
            raise ValidationError({"plantilla": f"«{fila.nombre}» lleva botones con parámetros: aún no se puede enviar."})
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


def resumen(fila: PlantillaMessenger) -> dict:
    return {
        "id": fila.pk, "nombre": fila.nombre, "idioma": fila.idioma, "categoria": fila.categoria, "estado": fila.estado,
        "variables": variables_de(fila), "texto": _componente(fila, "BODY").get("text") or "",
    }  # fmt: skip


def barrer() -> dict:
    """Cada Página con token, cuando le toca. Sin el permiso `page_utility_messaging`, Graph lo dice y solo se anota."""
    limite = timezone.now() - timedelta(hours=int(ajuste("CANAL_MESSENGER_PLANTILLAS_HORAS", 6)))
    resultado = {"sincronizadas": 0, "fallidas": 0}
    for bandeja in Bandeja.objects.filter(canal=SLUG, activa=True):
        pagina = pagina_de(bandeja)
        if not pagina or PlantillaMessenger.objects.filter(page_id=pagina, sincronizada_en__gte=limite).exists():
            continue
        try:
            sincronizar(bandeja)
            resultado["sincronizadas"] += 1
        except graph.TokenInvalido as error:
            tokens.marcar_invalido(tokens.cuenta_de(bandeja.credencial), error)
            resultado["fallidas"] += 1
        except (graph.ErrorGraph, tokens.CuentaDesconocida, tokens.LlaveInvalida) as error:
            log.warning("Messenger: no se pudieron sincronizar las plantillas de la bandeja %s: %s", bandeja.pk, error)
            resultado["fallidas"] += 1
    return resultado
