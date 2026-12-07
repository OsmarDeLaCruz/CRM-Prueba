"""Lo que leen a la vez las vistas y las acciones: filtros, reporte agrupado y tablas de Excel, para que una persona y un
agente vean lo mismo. El alcance sale siempre de `permisos.visibles`."""

from collections.abc import Mapping
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db.models import Count, F, Sum
from django.db.models.functions import TruncMonth

from djangom import permisos
from djangom.adjuntos.servicios import adjuntos_de
from djangom.exportar import CHUNK_EXPORTE, Columna, Tabla
from djangom.fechas import MESES
from djangom.organizacion.activa import de_organizacion
from djangom.periodo import periodo_y_aviso
from djangom.texto import buscar
from djangom.web.vistas import id_entero

from .models import CategoriaGasto, Estado, FormaPagoGasto, Gasto

AGRUPAR = ("categoria", "persona", "mes")
TITULOS = {"categoria": "Categoría", "persona": "Persona", "mes": "Mes"}
CERO = Decimal("0")
CENTAVO = Decimal("0.01")


def nombre_de(usuario) -> str:
    return usuario.get_full_name() or usuario.get_username()


def categorias_de(usuario, *, activas: bool = True):
    qs = de_organizacion(permisos.visibles(usuario, CategoriaGasto))
    return qs.filter(activo=True) if activas else qs


def visibles(usuario):
    return de_organizacion(permisos.visibles(usuario, Gasto)).select_related("categoria", "proveedor", "hecho_por")


def personas(usuario) -> list[dict]:
    """Quienes tienen gastos que este usuario ve: las opciones del filtro «persona»."""
    ids = visibles(usuario).order_by().values_list("hecho_por", flat=True).distinct()
    usuarios = get_user_model()._default_manager.filter(pk__in=ids).order_by("first_name", "last_name", "pk")
    return [{"id": u.pk, "nombre": nombre_de(u)} for u in usuarios]


def filtrar(usuario, params: Mapping, *, defecto: str | None = None):
    """(queryset, filtros, periodo) según q, estado, categoria, persona, forma_pago y periodo (mes específico, rango, año o
    atajo). Sin periodo y con `defecto=None` no se filtra por fecha: lo pendiente de aprobar no se esconde por ser viejo."""
    periodo, aviso = periodo_y_aviso(params, defecto=defecto)
    f = {
        "q": str(params.get("q") or "").strip(),
        "estado": params.get("estado") if params.get("estado") in Estado.values else "",
        "categoria": id_entero(str(params.get("categoria") or "")) or "",
        "persona": id_entero(str(params.get("persona") or "")) or "",
        "forma_pago": params.get("forma_pago") if params.get("forma_pago") in FormaPagoGasto.values else "",
        "aviso": aviso,
    }
    qs = visibles(usuario)
    if periodo is not None:
        qs = qs.filter(fecha__gte=periodo.desde, fecha__lte=periodo.hasta)
    if f["q"]:
        qs = buscar(qs, f["q"], ("busqueda",))
    if f["estado"]:
        qs = qs.filter(estado=f["estado"])
    if f["categoria"]:
        qs = qs.filter(categoria=f["categoria"])
    if f["persona"]:
        qs = qs.filter(hecho_por=f["persona"])
    if f["forma_pago"]:
        qs = qs.filter(forma_pago=f["forma_pago"])
    return qs, f, periodo


def del_reporte(usuario, params: Mapping):
    """El `filtrar` del reporte: sin periodo, este mes; sin estado, los que ya son gasto de la empresa."""
    qs, f, periodo = filtrar(usuario, params, defecto="este_mes")
    return (qs if f["estado"] else qs.filter(estado__in=Estado.contables())), f, periodo


def por(qs, agrupar: str) -> list[dict]:
    """Suma `qs` por «categoria», «persona» o «mes», en pesos: cada fila {clave, texto, cuantos, total}. Por mes, de la más
    vieja a la más nueva; lo demás, de mayor a menor."""
    if agrupar not in AGRUPAR:
        raise ValueError(f"No se agrupa por {agrupar!r}: {', '.join(AGRUPAR)}.")
    base = qs.order_by().select_related(None)
    sumas = {"cuantos": Count("pk"), "suma": Sum("total_mxn")}
    if agrupar == "mes":
        filas = list(base.annotate(clave=TruncMonth("fecha")).values("clave").annotate(**sumas).order_by("clave"))
        textos = {f["clave"]: f"{MESES[f['clave'].month - 1]} {f['clave'].year}" for f in filas}
    elif agrupar == "categoria":
        filas = list(base.values(clave=F("categoria")).annotate(**sumas).order_by("-suma", "clave"))
        textos = {c.pk: c.nombre for c in CategoriaGasto.objects.filter(pk__in=[f["clave"] for f in filas])}
    else:
        filas = list(base.values(clave=F("hecho_por")).annotate(**sumas).order_by("-suma", "clave"))
        usuarios = get_user_model()._default_manager.filter(pk__in=[f["clave"] for f in filas])
        textos = {u.pk: nombre_de(u) for u in usuarios}
    # SQLite suma sin decimales fijos y Postgres con ellos: la misma salida en los dos.
    return [
        {"clave": f["clave"], "texto": textos[f["clave"]], "cuantos": f["cuantos"], "total": f["suma"].quantize(CENTAVO)}
        for f in filas
    ]


def comprobantes_de(gasto: Gasto):
    return adjuntos_de(gasto)


COLUMNAS = (
    Columna("folio", "Folio"),
    Columna("fecha", "Fecha", "fecha"),
    Columna("persona", "Persona", ancho=24),
    Columna("categoria", "Categoría", ancho=24),
    Columna("concepto", "Concepto", ancho=40, envolver=True),
    Columna("proveedor", "Proveedor", ancho=30),
    Columna("estado", "Estado"),
    Columna("forma_pago", "Forma de pago"),
    Columna("moneda", "Moneda"),
    Columna("total", "Total", "dinero"),
    Columna("tipo_cambio", "Tipo de cambio", "decimal"),
    Columna("total_mxn", "Total en pesos", "dinero"),
    Columna("uuid", "UUID", ancho=38),
    Columna("referencia", "Referencia del reembolso", ancho=24),
)


def tabla_gastos(qs, periodo) -> Tabla:
    filas = []
    total = CERO
    for g in qs.iterator(chunk_size=CHUNK_EXPORTE):
        total += g.total_mxn
        filas.append({
            "folio": g.folio, "fecha": g.fecha, "persona": nombre_de(g.hecho_por), "categoria": g.categoria.nombre,
            "concepto": g.concepto, "proveedor": g.proveedor.nombre if g.proveedor_id else "",
            "estado": g.get_estado_display(), "forma_pago": g.get_forma_pago_display(), "moneda": g.moneda,
            "total": g.total, "tipo_cambio": g.tipo_cambio, "total_mxn": g.total_mxn, "uuid": g.uuid,
            "referencia": g.reembolso_referencia,
        })  # fmt: skip
    return Tabla("Gastos", COLUMNAS, filas, periodo=periodo, totales={"folio": "Total", "total_mxn": total})


def tabla_reporte(filas: list[dict], agrupar: str, periodo) -> Tabla:
    columnas = (
        Columna("texto", TITULOS[agrupar], ancho=30),
        Columna("cuantos", "Gastos", "entero"),
        Columna("total", "Total en pesos", "dinero"),
    )
    totales = {"texto": "Total", "cuantos": sum(f["cuantos"] for f in filas), "total": sum((f["total"] for f in filas), CERO)}
    return Tabla(f"Gastos por {TITULOS[agrupar].lower()}", columnas, filas, periodo=periodo, totales=totales)
