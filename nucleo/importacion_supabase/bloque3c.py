"""Bloque 3c: oportunidades del embudo (djangom.embudo con su ficha COEBSA), seguimientos y su enlace con las
cotizaciones.

- Las etapas de la base anterior se acomodan en las de ahora (ver ETAPAS); la de entonces queda en `extra`. Una
  oportunidad ganada o perdida va a la etapa Ganada o Perdida, sin importar en cuál se quedó.
- La probabilidad no se copia: en la base anterior salía de la categoría de forecast, que ahora vive en la ficha, y la
  oportunidad usa la de su etapa.
- Una oportunidad muestra la última versión de su cotización, y todas las versiones de la cadena quedan ligadas a ella,
  como hace `nueva_version`.
"""

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db import transaction
from djangom.actividades.models import Actividad, Estado
from djangom.contactos.models import Contacto, PersonaDeContacto
from djangom.embudo import servicios as embudo
from djangom.embudo.models import Etapa, Oportunidad, TipoEtapa
from djangom.ventas.models import Venta

from comercial.models import Cotizacion, FichaOportunidad, ResultadoSeguimiento
from nucleo.models import RazonSocial

from . import bloque3a
from .base import Contexto, decimal, fecha, fecha_hora, texto

ETAPAS = {"primera llamada": "Nueva", "levantamiento": "Calificada", "revision tecnica comercial": "Calificada",
          "cotizacion enviada": "Propuesta enviada", "negociacion": "Negociación", "cierre": "Negociación"}  # fmt: skip
CATEGORIAS = {"commit": "comprometido", "committed_risk": "comprometido_riesgo", "upside": "potencial", "omit": "omitido"}


def importar(ctx: Contexto) -> None:
    oportunidades(ctx)
    seguimientos(ctx)
    enlazar_cotizaciones(ctx)


def _sin_acentos(valor: str) -> str:
    return texto(valor).lower().translate(str.maketrans("áéíóúü", "aeiouu"))


def _etapa(ctx: Contexto, fila: dict, nombres_viejos: dict) -> Etapa:
    if fila["estado"] == "ganada":
        return Etapa.objects.filter(tipo=TipoEtapa.GANADA, activa=True).order_by("orden").first()
    if fila["estado"] == "perdida":
        return Etapa.objects.filter(tipo=TipoEtapa.PERDIDA, activa=True).order_by("orden").first()
    nueva = ETAPAS.get(_sin_acentos(nombres_viejos.get(fila.get("etapa_id"), "")))
    etapa = Etapa.objects.filter(tipo=TipoEtapa.ABIERTA, activa=True, nombre=nueva).first() if nueva else None
    return etapa or embudo.etapa_inicial()


def _razon(ctx: Contexto, fila: dict) -> RazonSocial:
    """La oportunidad no traía empresa: es la de su cotización o, sin ella, la de la cuenta del vendedor o COEBSA."""
    cot = ctx.objeto("cotizaciones", fila.get("cotizacion_id"), Cotizacion)
    if cot is not None:
        return cot.razon_social
    perfil = ctx.perfil(fila.get("vendedor_id")) or {}
    razon = ctx.objeto("razones_sociales", perfil.get("razon_social_default_id"), RazonSocial)
    return razon or RazonSocial.objects.filter(prefijo_folios="COE").first() or RazonSocial.objects.first()


def _ultima_version(cotizacion: Cotizacion) -> Cotizacion:
    while hasattr(cotizacion, "siguiente_version"):
        cotizacion = cotizacion.siguiente_version
    return cotizacion


def oportunidades(ctx: Contexto) -> None:
    viejas = {e["id"]: e["nombre"] for e in ctx.origen.filas("etapas_embudo")}
    criterios = {c["id"]: c["nombre"] for c in ctx.origen.filas("criterios_forecast")}
    for fila in ctx.origen.filas("oportunidades"):
        if ctx.objeto_id("oportunidades", fila["id"]):
            ctx.informe.existentes["oportunidades"] += 1
            continue
        cliente = ctx.objeto("clientes", fila.get("cliente_id"), Contacto)
        if cliente is None:
            ctx.informe.error(f"Oportunidad {fila['titulo']}: su cliente no se importó.")
            continue
        etapa = _etapa(ctx, fila, viejas)
        perdida = fila["estado"] == "perdida"
        motivo = None
        if perdida:
            nombre = texto(fila.get("motivo_perdida"))
            if not nombre:
                ctx.informe.aviso(f"Oportunidad {fila['titulo']}: perdida sin motivo, se pone «Otro».")
            motivo = bloque3a.motivo_perdida(ctx, nombre or "Otro")
        vendedor = ctx.usuario_de(fila.get("vendedor_id"))
        extra = {"etapa_anterior": viejas.get(fila.get("etapa_id"), "")}
        for clave in ("linea_marca", "competidor"):
            if texto(fila.get(clave)):
                extra[clave] = texto(fila[clave])
        if criterios.get(fila.get("criterio_id")):
            extra["criterio_forecast"] = criterios[fila["criterio_id"]]
        if vendedor is None and ctx.perfil(fila.get("vendedor_id")):
            extra["vendedor_anterior"] = ctx.perfil(fila["vendedor_id"]).get("nombre_completo", "")
        cerrada = fecha(fila.get("cerrada_en")) or (fecha(fila["updated_at"]) if fila["estado"] != "abierta" else None)
        datos = {
            "titulo": texto(fila["titulo"], 200) or "Oportunidad", "contacto": cliente,
            "persona": ctx.objeto("cliente_contactos", fila.get("contacto_id"), PersonaDeContacto),
            "responsable": vendedor, "monto": decimal(fila.get("monto_estimado"), None, 2) or 0,
            "moneda": fila.get("moneda") or "MXN", "cierre_estimado": fecha(fila.get("fecha_cierre_estimada")),
            "notas": (fila.get("descripcion") or "").strip(), "etapa": etapa, "motivo_perdida": motivo,
            "fecha_cierre": cerrada, "creado": fecha_hora(fila["created_at"]), "extra": extra,
        }  # fmt: skip
        try:
            with transaction.atomic():
                oportunidad = embudo.crear(ctx.usuario, datos)
                Oportunidad.objects.filter(pk=oportunidad.pk).update(
                    actualizado=fecha_hora(fila["updated_at"]),
                    etapa_desde=fecha_hora(fila.get("cerrada_en") or fila["updated_at"]),
                )
                FichaOportunidad.objects.create(
                    oportunidad=oportunidad, razon_social=_razon(ctx, fila),
                    categoria_forecast=CATEGORIAS.get(fila.get("categoria_forecast"), "potencial"),
                    disponibilidad=fila.get("disponibilidad") or "", proxima_accion=texto(fila.get("proxima_accion"), 200),
                    fecha_proxima_accion=fecha(fila.get("fecha_proxima_accion")),
                )  # fmt: skip
                ctx.ligar("oportunidades", fila["id"], oportunidad)
        except ValidationError as e:
            ctx.informe.error(f"Oportunidad {fila['titulo']}: {'; '.join(e.messages)}")
            continue
        ctx.informe.creados["oportunidades"] += 1


def seguimientos(ctx: Contexto) -> None:
    tipo_oportunidad = ContentType.objects.get_for_model(Oportunidad)
    for fila in ctx.origen.filas("seguimientos"):
        if ctx.objeto_id("seguimientos", fila["id"]):
            ctx.informe.existentes["seguimientos"] += 1
            continue
        oportunidad = ctx.objeto("oportunidades", fila["oportunidad_id"], Oportunidad)
        if oportunidad is None:
            ctx.informe.error(f"Seguimiento {fila['id']}: su oportunidad no se importó.")
            continue
        resultado = ctx.objeto("resultados_seguimiento", fila.get("resultado_id"), ResultadoSeguimiento)
        extra = {"seguimiento": True}
        if resultado is not None:
            extra |= {"resultado": resultado.pk, "resultado_nombre": resultado.nombre}
        descripcion = (fila.get("descripcion") or "").strip()
        cuando = fecha_hora(fila["fecha"])
        if texto(fila.get("proxima_accion")):
            extra["proxima_accion"] = texto(fila["proxima_accion"])
            extra["fecha_proxima_accion"] = fila.get("fecha_proxima_accion")
        usuario = ctx.usuario_de(fila.get("usuario_id"))
        actividad = Actividad.objects.create(
            tipo=fila.get("tipo") or "llamada", titulo=descripcion[:200] or "Seguimiento", notas=descripcion,
            vence=cuando.date(), responsable=usuario, estado=Estado.HECHA, resultado=resultado.nombre if resultado else "",
            cerrada_en=cuando, cerrada_por=usuario, content_type=tipo_oportunidad, object_id=str(oportunidad.pk),
            objeto_texto=str(oportunidad)[:200], creada_por=usuario, creada_en=fecha_hora(fila["created_at"]), extra=extra,
        )  # fmt: skip
        ctx.ligar("seguimientos", fila["id"], actividad)
        ctx.informe.creados["seguimientos"] += 1


def enlazar_cotizaciones(ctx: Contexto) -> None:
    """Cada oportunidad muestra la última versión de su cotización; todas las de la cadena quedan en la oportunidad."""
    tipo_venta = ContentType.objects.get_for_model(Venta)
    for fila in ctx.origen.filas("oportunidades"):
        oportunidad = ctx.objeto("oportunidades", fila["id"], Oportunidad)
        cotizacion = ctx.objeto("cotizaciones", fila.get("cotizacion_id"), Cotizacion)
        if oportunidad is None or cotizacion is None or oportunidad.documento_id:
            continue
        ultima = _ultima_version(cotizacion)
        Oportunidad.objects.filter(pk=oportunidad.pk).update(documento_tipo=tipo_venta, documento_id=str(ultima.venta_id))
        cadena, actual = [], cotizacion
        while actual is not None:
            cadena.append(actual.pk)
            actual = actual.padre
        cadena += [ultima.pk] if ultima.pk not in cadena else []
        Cotizacion.objects.filter(pk__in=cadena).update(oportunidad=oportunidad)
        ctx.informe.creados["oportunidades con su cotización"] += 1
