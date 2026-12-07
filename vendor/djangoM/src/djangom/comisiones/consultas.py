"""Lo que leen a la vez las vistas y las acciones, para que una persona y un agente vean lo mismo."""

from collections.abc import Mapping
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db.models import Count, DecimalField, F, Q, Sum, Value
from django.db.models.functions import Coalesce

from djangom import permisos
from djangom.exportar import CHUNK_EXPORTE, Columna, Tabla
from djangom.fechas import MESES
from djangom.periodo import periodo_y_aviso
from djangom.texto import buscar
from djangom.web.vistas import id_entero

from .apps import MODULO
from .models import CENTAVO, CERO, Comision, EstadoPeriodo, PeriodoComision, TipoComision

AGRUPAR = ("comisionista", "mes")
DINERO = DecimalField(max_digits=18, decimal_places=2)
PAGADA = Q(pagada_el__isnull=False)


def _suma(condicion: Q | None = None):
    return Coalesce(Sum("monto", filter=condicion), Value(CERO), output_field=DINERO)


SUMAS = {"cuantas": Count("pk"), "neto": _suma(), "pagado": _suma(PAGADA)}


def _al_centavo(valor: Decimal) -> Decimal:
    """SQLite suma sin decimales fijos y Postgres con ellos: la misma salida en los dos."""
    return Decimal(valor).quantize(CENTAVO)


def nombre_de(usuario) -> str:
    return usuario.get_full_name() or usuario.get_username()


def cierre_de(mes, organizacion) -> PeriodoComision | None:
    """La fila que tiene cerrado ese mes para esa organización (instancia o pk), o None si está abierto. La de sin
    organización cuenta para todas: es un cierre de antes de la primera organización."""
    return (
        PeriodoComision.objects.filter(mes=mes, estado=EstadoPeriodo.CERRADO)
        .filter(Q(organizacion=organizacion) | Q(organizacion__isnull=True))
        .first()
    )


def personas():
    """Usuarios activos que ven el módulo: a quienes se les puede poner una regla o un ajuste.

    shortcut: revisa el permiso usuario por usuario, como djangom.proyectos; basta para equipos de decenas y solo corre al
    armar un formulario. Mejorarlo si un CRM llega a cientos de cuentas."""
    Usuario = get_user_model()
    activos = Usuario._default_manager.filter(is_active=True)
    ids = [u.pk for u in activos if permisos.puede(u, f"{MODULO}.ver")]
    return activos.filter(pk__in=ids).order_by(Usuario.USERNAME_FIELD)


def filtrar(usuario, params: Mapping):
    """(queryset, filtros, periodo) con el alcance del usuario: periodo (mes específico, rango, año o atajo; sin nada, este
    mes) contra el mes en que cuenta cada fila, comisionista, tipo, fuente, pagada («si»/«no») y q (referencia)."""
    periodo, aviso = periodo_y_aviso(params)
    tipo = params.get("tipo") or ""
    pagada = params.get("pagada") or ""
    f = {
        "q": (params.get("q") or "").strip()[:120],
        "comisionista": id_entero(str(params.get("comisionista") or "")) or "",
        "tipo": tipo if tipo in TipoComision.values else "",
        "fuente": (params.get("fuente") or "").strip()[:60],
        "pagada": pagada if pagada in ("si", "no") else "",
        "aviso": aviso,
    }
    qs = permisos.visibles(usuario, Comision).select_related("comisionista", "regla", "revierte", "reverso")
    qs = qs.filter(periodo__gte=periodo.desde.replace(day=1), periodo__lte=periodo.hasta)
    if f["comisionista"]:
        qs = qs.filter(comisionista=f["comisionista"])
    if f["tipo"]:
        qs = qs.filter(tipo=f["tipo"])
    if f["fuente"]:
        qs = qs.filter(fuente=f["fuente"])
    if f["pagada"]:
        qs = qs.filter(pagada_el__isnull=f["pagada"] == "no")
    return buscar(qs, f["q"], ["referencia", "referencia_pago"]), f, periodo


def _completa(fila: dict) -> dict:
    neto, pagado = _al_centavo(fila["neto"]), _al_centavo(fila["pagado"])
    return {**fila, "neto": neto, "pagado": pagado, "por_pagar": neto - pagado}


def totales(qs) -> dict:
    """{cuantas, neto, pagado, por_pagar} de `qs` ya con su alcance y periodo."""
    return _completa(qs.order_by().aggregate(**SUMAS))


def agrupados(qs, agrupar: str) -> list[dict]:
    """Suma por «comisionista» (de más a menos) o por «mes» (del más viejo al más nuevo). Cada fila: {clave, texto, cuantas,
    neto, pagado, por_pagar}."""
    if agrupar not in AGRUPAR:
        raise ValueError(f"No se agrupa por {agrupar!r}: {', '.join(AGRUPAR)}.")
    base = qs.order_by()
    if agrupar == "mes":
        filas = list(base.values(grupo=F("periodo")).annotate(**SUMAS).order_by("grupo"))
        textos = {f["grupo"]: f"{MESES[f['grupo'].month - 1]} {f['grupo'].year}" for f in filas}
    else:
        filas = list(base.values(grupo=F("comisionista")).annotate(**SUMAS).order_by("-neto", "grupo"))
        usuarios = get_user_model()._default_manager.filter(pk__in=[f["grupo"] for f in filas])
        textos = {u.pk: nombre_de(u) for u in usuarios}
    return [_completa({**f, "clave": f["grupo"], "texto": textos[f["grupo"]]}) for f in filas]


COLUMNAS = (
    Columna("periodo", "Mes", "fecha"),
    Columna("fecha", "Fecha", "fecha"),
    Columna("comisionista", "Comisionista", ancho=24),
    Columna("tipo", "Tipo"),
    Columna("referencia", "Referencia", ancho=30),
    Columna("base", "Base", "dinero"),
    Columna("porcentaje", "Porcentaje", "decimal"),
    Columna("monto", "Comisión", "dinero"),
    Columna("pagada_el", "Pagada el", "fecha"),
    Columna("referencia_pago", "Referencia del pago", ancho=24),
    Columna("motivo", "Motivo", ancho=40, envolver=True),
)


def tabla(qs, periodo) -> Tabla:
    """La tabla de exportar: las filas de la pantalla, con el neto."""
    filas, total = [], CERO
    for c in qs.iterator(chunk_size=CHUNK_EXPORTE):
        total += c.monto
        filas.append({
            "periodo": c.periodo, "fecha": c.fecha, "comisionista": nombre_de(c.comisionista),
            "tipo": c.get_tipo_display(), "referencia": c.referencia, "base": c.base, "porcentaje": c.porcentaje,
            "monto": c.monto, "pagada_el": c.pagada_el, "referencia_pago": c.referencia_pago, "motivo": c.motivo,
        })  # fmt: skip
    return Tabla("Comisiones", COLUMNAS, filas, periodo=periodo, totales={"comisionista": "Total", "monto": total})
