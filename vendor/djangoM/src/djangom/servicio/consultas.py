"""Lo que leen a la vez las vistas y las acciones: una sola definición de los filtros y de qué comentarios ve quién."""

from collections.abc import Mapping

from django.db.models import F

from djangom import permisos
from djangom.periodo import periodo_y_aviso
from djangom.texto import buscar
from djangom.web.vistas import id_entero

from . import reloj
from .apps import MODULO
from .models import Comentario, Prioridad, Ticket
from .reloj import FINALES, VIVOS

# Sin el texto de comentarios (un `?q=` adivinaría lo interno) ni el RFC o correo del contacto.
CAMPOS_BUSQUEDA = ["busqueda", "contacto__busqueda_nombre"]
GRUPOS = {"vivos": "Abiertos", "finales": "Resueltos y cerrados", "todos": "Todos"}


def asignado_pedido(params: Mapping) -> str | int:
    """«yo», «sin», la pk de un usuario o "" (todos)."""
    valor = params.get("asignado") or ""
    return valor if valor in ("yo", "sin") else (id_entero(valor) or "")


def por_asignado(qs, usuario, valor):
    if valor == "yo":
        return qs.filter(asignado=usuario)
    if valor == "sin":
        return qs.filter(asignado__isnull=True)
    return qs.filter(asignado=valor) if valor else qs


def filtrar(usuario, params: Mapping):
    """(queryset, filtros, periodo de alta) de la lista según q, grupo, estado, prioridad, categoria, asignado, contacto,
    vencidos y el periodo. Sin `grupo`, los vivos (todos si se pide un estado)."""
    periodo, aviso = periodo_y_aviso(params, defecto=None)
    estado = id_entero(params.get("estado") or "")
    grupo = params.get("grupo")
    f = {
        "q": (params.get("q") or "").strip()[:120],
        "grupo": grupo if grupo in GRUPOS else ("todos" if estado else "vivos"),
        "estado": estado or "",
        "prioridad": params.get("prioridad") if params.get("prioridad") in Prioridad.values else "",
        "categoria": id_entero(params.get("categoria") or "") or "",
        "contacto": id_entero(params.get("contacto") or "") or "",
        "asignado": asignado_pedido(params),
        "vencidos": str(params.get("vencidos") or "") in ("1", "true", "on"),
        "aviso": aviso,
    }
    qs = permisos.visibles(usuario, Ticket).select_related("contacto", "estado", "categoria", "asignado")
    if f["grupo"] != "todos":
        qs = qs.filter(estado__grupo__in=VIVOS if f["grupo"] == "vivos" else FINALES)
    for campo in ("estado", "prioridad", "categoria", "contacto"):
        if f[campo]:
            qs = qs.filter(**{campo: f[campo]})
    qs = por_asignado(qs, usuario, f["asignado"])
    if f["vencidos"]:
        qs = qs.filter(reloj.q_cualquier_vencido())
    if periodo is not None:
        qs = qs.filter(creado__gte=periodo.inicio_dt(), creado__lt=periodo.fin_dt())
    if f["q"]:
        qs = buscar(qs, f["q"], CAMPOS_BUSQUEDA)
    return qs.order_by("vence_resolucion", "-creado", "-pk"), f, periodo


def cola(usuario):
    """Lo vivo sin asignar que el usuario ve, para tomar: primero lo que vence antes y, sin vencimiento, lo más viejo."""
    return (
        permisos.visibles(usuario, Ticket)
        .filter(asignado__isnull=True, estado__grupo__in=VIVOS)
        .select_related("contacto", "estado", "categoria", "asignado")
        .order_by(F("vence_resolucion").asc(nulls_last=True), "creado", "pk")
    )


def puede_ver_internos(usuario) -> bool:
    return permisos.puede(usuario, f"{MODULO}.editar")


def comentarios_para(usuario, ticket: Ticket):
    """Los comentarios que este usuario lee en el detalle: quien solo ve el módulo no recibe los internos."""
    qs = Comentario.objects.filter(ticket=ticket).select_related("autor")
    return qs if puede_ver_internos(usuario) else qs.filter(publico=True)


def conversacion_publica(ticket: Ticket) -> dict:
    """Lo único que sale por la vía externa, sea quien sea el que lee: el asunto, la descripción y lo público."""
    return {
        "folio": ticket.folio,
        "asunto": ticket.asunto,
        "descripcion": ticket.descripcion,
        "comentarios": list(Comentario.objects.filter(ticket=ticket, publico=True).select_related("autor")),
    }
