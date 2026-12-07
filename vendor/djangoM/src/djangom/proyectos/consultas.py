"""Lo que leen a la vez las vistas y las acciones: saldo, filtros de los listados, agrupados y la tabla de exportar, para
que una persona y un agente vean lo mismo."""

from collections.abc import Mapping
from datetime import date
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db.models import F, Q, Sum
from django.db.models.functions import TruncMonth
from django.utils import timezone

from djangom import permisos
from djangom.conf import ajuste
from djangom.exportar import CHUNK_EXPORTE, Columna, Tabla
from djangom.fechas import MESES
from djangom.periodo import periodo_y_aviso
from djangom.texto import buscar
from djangom.web.vistas import id_entero

from . import saldos
from .apps import MODULO
from .models import PaqueteHoras, Proyecto, RegistroHoras, estados, estados_cerrados

AGRUPAR = ("proyecto", "persona", "mes")
CERO = Decimal("0")
CENTESIMO = Decimal("0.01")
ABIERTOS = "abiertos"
TODOS = "todos"


def nombre_de(usuario) -> str:
    return usuario.get_full_name() or usuario.get_username()


def saldos_de(proyectos, al: date | None = None) -> dict[int, saldos.Saldo]:
    """{pk: Saldo} con dos consultas, sean cuantos sean. Siempre sobre todas las horas del proyecto, no solo las que ve
    quien pregunta: el saldo es uno."""
    al = al or timezone.localdate()
    ids = [p.pk for p in proyectos]
    paquetes = {pk: [] for pk in ids}
    for paquete in PaqueteHoras.objects.filter(proyecto__in=ids, activo=True):
        paquetes[paquete.proyecto_id].append(paquete)
    cargos = {pk: [] for pk in ids}
    filas = RegistroHoras.objects.filter(proyecto__in=ids, facturable=True, anulado=False, fecha__lte=al)
    for pk, fecha, horas in filas.order_by().values_list("proyecto", "fecha", "horas"):
        cargos[pk].append((fecha, horas))
    aviso = Decimal(str(ajuste("PROYECTOS_AVISO_DESDE", saldos.AVISO_DESDE)))
    return {pk: saldos.calcular(paquetes[pk], cargos[pk], al, aviso) for pk in ids}


def saldo_de(proyecto: Proyecto, al: date | None = None) -> saldos.Saldo:
    return saldos_de([proyecto], al)[proyecto.pk]


def por_agotarse(usuario, al: date | None = None) -> list[tuple[Proyecto, saldos.Saldo]]:
    """Los proyectos abiertos que el usuario ve y ya pasaron el umbral o se excedieron."""
    qs = permisos.visibles(usuario, Proyecto.objects.exclude(estado__in=estados_cerrados())).select_related("contacto")
    lista = list(qs.filter(pk__in=PaqueteHoras.objects.filter(activo=True).values("proyecto")))
    cuentas = saldos_de(lista, al)
    return [(p, cuentas[p.pk]) for p in lista if cuentas[p.pk].por_agotarse]


def personas():
    """Usuarios activos que pueden tener horas o un proyecto: los que ven el módulo.

    shortcut: revisa el permiso usuario por usuario; basta para equipos de decenas y solo corre al armar un formulario
    o una lista de personas. Mejorarlo si un CRM llega a cientos de cuentas."""
    Usuario = get_user_model()
    activos = Usuario._default_manager.filter(is_active=True)
    ids = [u.pk for u in activos if permisos.puede(u, f"{MODULO}.ver")]
    return activos.filter(pk__in=ids).order_by(Usuario.USERNAME_FIELD)


def filtrar_proyectos(usuario, params: Mapping):
    """(queryset, filtros) del listado: q, estado («abiertos», «todos» o un estado), contacto y responsable."""
    pedido = params.get("estado") or ABIERTOS
    f = {
        "q": (params.get("q") or "").strip()[:120],
        "estado": pedido if pedido in dict(estados()) or pedido == TODOS else ABIERTOS,
        "contacto": id_entero(str(params.get("contacto") or "")) or "",
        "responsable": id_entero(str(params.get("responsable") or "")) or "",
    }
    qs = permisos.visibles(usuario, Proyecto).select_related("contacto", "responsable")
    if f["estado"] == ABIERTOS:
        qs = qs.exclude(estado__in=estados_cerrados())
    elif f["estado"] != TODOS:
        qs = qs.filter(estado=f["estado"])
    if f["contacto"]:
        qs = qs.filter(contacto=f["contacto"])
    if f["responsable"]:
        qs = qs.filter(responsable=f["responsable"])
    return buscar(qs, f["q"], ["nombre", "contacto__nombre"]), f


def filtrar_horas(usuario, params: Mapping):
    """(queryset, filtros, periodo) del listado: periodo (mes específico, rango, año o atajo; sin nada, este mes),
    proyecto, persona, facturable («si»/«no») y anuladas («1» para incluirlas)."""
    periodo, aviso = periodo_y_aviso(params)
    f = {
        "proyecto": id_entero(str(params.get("proyecto") or "")) or "",
        "persona": id_entero(str(params.get("persona") or "")) or "",
        "facturable": params.get("facturable") if params.get("facturable") in ("si", "no") else "",
        "anuladas": str(params.get("anuladas") or "") == "1",
        "aviso": aviso,
    }
    qs = permisos.visibles(usuario, RegistroHoras).select_related("proyecto__contacto", "usuario")
    qs = qs.filter(fecha__gte=periodo.desde, fecha__lte=periodo.hasta)
    if not f["anuladas"]:
        qs = qs.filter(anulado=False)
    if f["proyecto"]:
        qs = qs.filter(proyecto=f["proyecto"])
    if f["persona"]:
        qs = qs.filter(usuario=f["persona"])
    if f["facturable"]:
        qs = qs.filter(facturable=f["facturable"] == "si")
    return qs, f, periodo


def horas_por(qs, agrupar: str) -> list[dict]:
    """Suma `qs` (ya con su alcance y periodo) por «proyecto», «persona» o «mes». Las anuladas nunca suman.

    Cada fila: {clave, texto, horas, facturables, no_facturables}. Por mes, de la más vieja a la más nueva; lo demás, de
    más a menos horas."""
    if agrupar not in AGRUPAR:
        raise ValueError(f"No se agrupa por {agrupar!r}: {', '.join(AGRUPAR)}.")
    base = qs.filter(anulado=False).order_by()
    sumas = {"horas_suma": Sum("horas"), "facturables": Sum("horas", filter=Q(facturable=True))}
    if agrupar == "mes":
        filas = list(base.annotate(clave=TruncMonth("fecha")).values("clave").annotate(**sumas).order_by("clave"))
        textos = {f["clave"]: f"{MESES[f['clave'].month - 1]} {f['clave'].year}" for f in filas}
    elif agrupar == "proyecto":
        filas = list(base.values(clave=F("proyecto")).annotate(**sumas).order_by("-horas_suma", "clave"))
        textos = {p.pk: str(p) for p in Proyecto.objects.filter(pk__in=[f["clave"] for f in filas])}
    else:
        filas = list(base.values(clave=F("usuario")).annotate(**sumas).order_by("-horas_suma", "clave"))
        usuarios = get_user_model()._default_manager.filter(pk__in=[f["clave"] for f in filas])
        textos = {u.pk: nombre_de(u) for u in usuarios}
    resultado = []
    for fila in filas:
        # SQLite suma sin decimales fijos y Postgres con ellos: la misma salida en los dos.
        total = fila["horas_suma"].quantize(CENTESIMO)
        facturables = (fila["facturables"] or CERO).quantize(CENTESIMO)
        resultado.append({
            "clave": fila["clave"], "texto": textos[fila["clave"]], "horas": total, "facturables": facturables,
            "no_facturables": total - facturables,
        })  # fmt: skip
    return resultado


COLUMNAS_HORAS = (
    Columna("fecha", "Fecha", "fecha"),
    Columna("proyecto", "Proyecto", ancho=30),
    Columna("contacto", "Contacto", ancho=30),
    Columna("persona", "Persona", ancho=24),
    Columna("horas", "Horas", "decimal"),
    Columna("facturable", "Facturable"),
    Columna("anulado", "Anulado"),
    Columna("descripcion", "Descripción", ancho=50, envolver=True),
)


def tabla_horas(qs, periodo) -> Tabla:
    """La tabla de exportar: lo mismo que lista la pantalla, con el total sin anuladas."""
    filas = []
    total = CERO
    for r in qs.iterator(chunk_size=CHUNK_EXPORTE):
        if not r.anulado:
            total += r.horas
        filas.append({
            "fecha": r.fecha, "proyecto": r.proyecto.nombre, "contacto": r.proyecto.contacto.nombre,
            "persona": nombre_de(r.usuario), "horas": r.horas, "facturable": "Sí" if r.facturable else "No",
            "anulado": "Sí" if r.anulado else "No", "descripcion": r.descripcion,
        })  # fmt: skip
    return Tabla("Horas", COLUMNAS_HORAS, filas, periodo=periodo, totales={"proyecto": "Total", "horas": total})
