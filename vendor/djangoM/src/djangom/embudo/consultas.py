"""Lo que leen a la vez las vistas y las acciones del embudo: una sola definición del filtro de la lista, del filtro por
responsable y de la línea de etapas, para que una persona y un agente vean las mismas oportunidades."""

from collections.abc import Mapping

from django.db.models import Q
from django.utils import timezone

from djangom import permisos
from djangom.auditoria import registros_de
from djangom.conf import ajuste
from djangom.periodo import periodo_y_aviso
from djangom.texto import buscar
from djangom.web.vistas import id_entero

from . import servicios
from .models import Etapa, Oportunidad, TipoEtapa, origenes

# Título y notas por su columna; del contacto solo nombre y nombre comercial, como antes. Consejo 2026-10-31: no
# «contacto__busqueda», que trae RFC y correo; quien ve la oportunidad pero no el contacto los adivinaba con `?q=`
# («busqueda_nombres» tampoco: suma razón social).
CAMPOS_BUSQUEDA = ["busqueda", "contacto__busqueda_nombre"]
ESTADOS = {"abiertas": "Abiertas", "ganadas": "Ganadas", "perdidas": "Perdidas", "todas": "Todas"}
TIPO_DE_ESTADO = {"abiertas": TipoEtapa.ABIERTA, "ganadas": TipoEtapa.GANADA, "perdidas": TipoEtapa.PERDIDA}
PREFIJO_CIERRE = "cierre"


def monedas_del_embudo() -> list[str]:
    return list(ajuste("EMBUDO_MONEDAS", ["MXN", "USD"])) or ["MXN"]


def responsable_pedido(params: Mapping) -> str | int:
    """«yo», «sin», la pk de un usuario o "" (todos), de `responsable` en los parámetros."""
    valor = params.get("responsable") or ""
    return valor if valor in ("yo", "sin") else (id_entero(valor) or "")


def por_responsable(qs, usuario, valor):
    if valor == "yo":
        return qs.filter(responsable=usuario)
    if valor == "sin":
        return qs.filter(responsable__isnull=True)
    return qs.filter(responsable=valor) if valor else qs


def filtrar(usuario, params: Mapping):
    """(queryset, filtros, periodo de cierre) de la lista según q, estado, etapa, responsable, origen y el periodo de
    cierre (prefijo «cierre»): la fecha real de cierre de una cerrada o el cierre estimado de una abierta."""
    periodo, aviso = periodo_y_aviso(params, prefijo=PREFIJO_CIERRE, defecto=None)
    etapa = id_entero(params.get("etapa") or "")
    f = {
        "q": (params.get("q") or "").strip()[:120],
        "estado": params.get("estado") if params.get("estado") in ESTADOS else ("todas" if etapa else "abiertas"),
        "etapa": etapa or "",
        "responsable": responsable_pedido(params),
        "origen": params.get("origen") if params.get("origen") in dict(origenes()) else "",
        "aviso": aviso,
    }
    qs = permisos.visibles(usuario, Oportunidad).select_related("contacto", "etapa", "responsable", "motivo_perdida")
    if f["estado"] in TIPO_DE_ESTADO:
        qs = qs.filter(etapa__tipo=TIPO_DE_ESTADO[f["estado"]])
    if f["etapa"]:
        qs = qs.filter(etapa=f["etapa"])
    qs = por_responsable(qs, usuario, f["responsable"])
    if f["origen"]:
        qs = qs.filter(origen=f["origen"])
    if periodo is not None:
        cerrada = Q(fecha_cierre__gte=periodo.desde, fecha_cierre__lte=periodo.hasta)
        estimada = Q(fecha_cierre__isnull=True, cierre_estimado__gte=periodo.desde, cierre_estimado__lte=periodo.hasta)
        qs = qs.filter(cerrada | estimada)
    if f["q"]:
        qs = buscar(qs, f["q"], CAMPOS_BUSQUEDA)
    return qs.order_by("cierre_estimado", "-monto", "pk"), f, periodo


def linea_de_etapas(o) -> list[dict]:
    """Los pasos de etapa de la oportunidad, del primero al último, con cuánto duró cada estancia."""
    pasos = list(
        registros_de(Oportunidad)
        .filter(object_id=str(o.pk), estado_campo=servicios.ESTADO)
        .order_by("fecha", "pk")
        .select_related("usuario")
    )
    # Solo las etapas que aparecen en sus pasos, no el catálogo entero por cada detalle.
    ids = {r.estado_valor for r in pasos if r.estado_valor.isdigit()}
    etapas = {str(e.pk): e for e in Etapa.objects.filter(pk__in=ids)} if ids else {}
    linea = []
    for i, r in enumerate(pasos):
        hasta = pasos[i + 1].fecha if i + 1 < len(pasos) else None
        fin = hasta or timezone.now()
        linea.append({
            "etapa": etapas.get(r.estado_valor), "desde": r.fecha, "hasta": hasta, "dias": (fin - r.fecha).days,
            "quien": r.quien, "actual": hasta is None,
        })  # fmt: skip
    return linea
