"""Los indicadores del embudo como se calculaban antes del banco de carga 2026-10-31 (en Python, sobre toda la
bitácora): la referencia contra la que test_embudo_rendimiento compara el cálculo en SQL. No se usa en el paquete."""

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from django.db.models import CharField, Count, Q, Sum
from django.db.models.functions import Cast
from django.utils import timezone

from djangom.auditoria import registros_de
from djangom.embudo.models import Etapa, Oportunidad, TipoEtapa, ponderado, probabilidad_de
from djangom.fechas import nombre_mes

CERO = Decimal("0.00")
ESTADO = "etapa"


def _tasa(parte: int, total: int) -> float | None:
    return parte / total if total else None


@dataclass
class MesPronostico:
    anio: int
    mes: int
    ganado: Decimal = CERO
    ponderado: Decimal = CERO
    bruto: Decimal = CERO  # Σ monto de las abiertas sin ponderar: el techo si todas se ganaran
    abiertas: int = 0
    ganadas: int = 0

    @property
    def total(self) -> Decimal:
        return self.ganado + self.ponderado

    @property
    def etiqueta(self) -> str:
        return f"{nombre_mes(self.mes, corto=True)} {self.anio}"


@dataclass
class Pronostico:
    moneda: str
    meses: list[MesPronostico]
    sin_cierre: int = 0  # abiertas de la moneda sin cierre estimado: no entran a ningún mes
    atrasadas: int = 0  # abiertas con el cierre estimado ya pasado

    @property
    def ganado(self) -> Decimal:
        return sum((m.ganado for m in self.meses), CERO)

    @property
    def ponderado(self) -> Decimal:
        return sum((m.ponderado for m in self.meses), CERO)

    @property
    def bruto(self) -> Decimal:
        return sum((m.bruto for m in self.meses), CERO)

    @property
    def total(self) -> Decimal:
        return self.ganado + self.ponderado


def _de_tipo(qs, tipo: str):
    return qs.filter(etapa__tipo=tipo)


def pronostico(qs, periodo, moneda: str = "MXN", hoy: date | None = None) -> Pronostico:
    """El pronóstico de cada mes del periodo (ver el docstring del módulo)."""
    hoy = hoy or timezone.localdate()
    meses = {(a, m): MesPronostico(a, m) for a, m in periodo.meses()}
    qs = qs.filter(moneda=moneda).order_by()
    abiertas = _de_tipo(qs, TipoEtapa.ABIERTA)
    del_periodo = abiertas.filter(cierre_estimado__gte=periodo.desde, cierre_estimado__lte=periodo.hasta)
    for monto, propia, de_etapa, cierre in del_periodo.values_list(
        "monto", "probabilidad", "etapa__probabilidad", "cierre_estimado"
    ):
        fila = meses[(cierre.year, cierre.month)]
        fila.ponderado += ponderado(monto, probabilidad_de(TipoEtapa.ABIERTA, propia, de_etapa))
        fila.bruto += monto
        fila.abiertas += 1
    ganadas = _de_tipo(qs, TipoEtapa.GANADA).filter(fecha_cierre__gte=periodo.desde, fecha_cierre__lte=periodo.hasta)
    for monto, cierre in ganadas.values_list("monto", "fecha_cierre"):
        fila = meses[(cierre.year, cierre.month)]
        fila.ganado += monto
        fila.ganadas += 1
    conteo = abiertas.aggregate(
        sin_cierre=Count("pk", filter=Q(cierre_estimado__isnull=True)),
        atrasadas=Count("pk", filter=Q(cierre_estimado__lt=hoy)),
    )
    return Pronostico(moneda, list(meses.values()), conteo["sin_cierre"], conteo["atrasadas"])


@dataclass
class FilaEtapa:
    etapa: Etapa
    cantidad: int = 0
    monto: Decimal = CERO
    ponderado: Decimal = CERO


@dataclass
class EmbudoHoy:
    moneda: str
    filas: list[FilaEtapa]
    otras_monedas: int = 0  # abiertas en otra moneda: cuentan en `cantidad`, no en los montos

    @property
    def cantidad(self) -> int:
        return sum(f.cantidad for f in self.filas)

    @property
    def monto(self) -> Decimal:
        return sum((f.monto for f in self.filas), CERO)

    @property
    def ponderado(self) -> Decimal:
        return sum((f.ponderado for f in self.filas), CERO)


def embudo_hoy(qs, moneda: str = "MXN") -> EmbudoHoy:
    """Las abiertas de hoy por etapa abierta activa, en el orden del embudo."""
    filas = {e.pk: FilaEtapa(e) for e in Etapa.objects.filter(activa=True, tipo=TipoEtapa.ABIERTA)}
    otras = 0
    abiertas = _de_tipo(qs, TipoEtapa.ABIERTA).order_by()
    for etapa_id, monto, mon, propia, de_etapa in abiertas.values_list(
        "etapa_id", "monto", "moneda", "probabilidad", "etapa__probabilidad"
    ):
        fila = filas.get(etapa_id)
        if fila is None:  # una etapa desactivada con oportunidades todavía dentro: no es columna del embudo
            continue
        fila.cantidad += 1
        if mon != moneda:
            otras += 1
            continue
        fila.monto += monto
        fila.ponderado += ponderado(monto, probabilidad_de(TipoEtapa.ABIERTA, propia, de_etapa))
    return EmbudoHoy(moneda, list(filas.values()), otras)


def _pasos_por_oportunidad(qs) -> dict[int, list[tuple]]:
    """{pk: [(fecha, etapa_pk), …]} de los pasos de etapa en la bitácora, en orden, para las oportunidades de `qs`."""
    claves = qs.order_by().annotate(dm_clave=Cast("pk", CharField())).values("dm_clave")
    registros = (
        registros_de(Oportunidad)
        .filter(estado_campo=ESTADO, object_id__in=claves)
        .order_by("fecha", "pk")
        .values_list("object_id", "fecha", "estado_valor")
    )
    pasos: dict[int, list[tuple]] = defaultdict(list)
    for clave, fecha, valor in registros:
        if valor.isdigit():
            pasos[int(clave)].append((fecha, int(valor)))
    return pasos


@dataclass
class Paso:
    titulo: str
    cantidad: int
    tasa: float | None = None  # contra el paso anterior
    etapa: Etapa | None = None


@dataclass
class Conversion:
    creadas: int
    pasos: list[Paso] = field(default_factory=list)
    ganadas: int = 0
    perdidas: int = 0
    abiertas: int = 0

    @property
    def tasa_ganada(self) -> float | None:
        """Creada → ganada."""
        return _tasa(self.ganadas, self.creadas)


def conversion(qs, periodo) -> Conversion:
    """Conversión de la cohorte creada en el periodo (ver el docstring del módulo)."""
    cohorte = qs.filter(creado__gte=periodo.inicio_dt(), creado__lt=periodo.fin_dt()).order_by()
    etapas = {e.pk: e for e in Etapa.objects.all()}
    abiertas = [e for e in etapas.values() if e.activa and e.abierta]
    abiertas.sort(key=lambda e: (e.orden, e.pk))
    actuales = dict(cohorte.values_list("pk", "etapa_id"))
    resultado = Conversion(creadas=len(actuales))
    if not actuales:
        return resultado
    pasos = _pasos_por_oportunidad(cohorte)
    entrada = abiertas[0].orden if abiertas else 0
    alcance = []
    for pk, etapa_id in actuales.items():
        actual = etapas[etapa_id]
        if actual.ganada:
            resultado.ganadas += 1
        elif actual.perdida:
            resultado.perdidas += 1
        else:
            resultado.abiertas += 1
        visitadas = {e for _, e in pasos.get(pk, [])} | {etapa_id}
        ordenes = [etapas[e].orden for e in visitadas if e in etapas and etapas[e].abierta]
        alcance.append(float("inf") if actual.ganada else max([entrada, *ordenes]))
    anterior = None
    for etapa in abiertas:
        n = sum(1 for a in alcance if a >= etapa.orden)
        resultado.pasos.append(Paso(etapa.nombre, n, _tasa(n, anterior) if anterior is not None else None, etapa))
        anterior = n
    resultado.pasos.append(Paso("Ganadas", resultado.ganadas, _tasa(resultado.ganadas, anterior or 0)))
    return resultado


@dataclass
class TiempoEtapa:
    etapa: Etapa
    dias: float | None  # promedio, con un decimal; None sin estancias terminadas
    estancias: int


def tiempos_por_etapa(qs, periodo=None) -> list[TiempoEtapa]:
    """Días promedio en cada etapa abierta activa (ver el docstring del módulo)."""
    abiertas = list(Etapa.objects.filter(activa=True, tipo=TipoEtapa.ABIERTA).order_by("orden", "pk"))
    duraciones: dict[int, list[float]] = defaultdict(list)
    for pasos in _pasos_por_oportunidad(qs).values():
        for (llegada, etapa_id), (salida, siguiente) in zip(pasos, pasos[1:], strict=False):
            if siguiente == etapa_id:
                continue
            if periodo is not None and not periodo.contiene(timezone.localdate(salida)):
                continue
            duraciones[etapa_id].append((salida - llegada).total_seconds() / 86400)
    resultado = []
    for etapa in abiertas:
        lista = duraciones.get(etapa.pk, [])
        promedio = round(sum(lista) / len(lista), 1) if lista else None
        resultado.append(TiempoEtapa(etapa, promedio, len(lista)))
    return resultado


@dataclass
class Cierres:
    moneda: str
    ganadas: int = 0
    monto_ganado: Decimal = CERO
    perdidas: int = 0
    monto_perdido: Decimal = CERO

    @property
    def tasa_exito(self) -> float | None:
        """Ganadas entre las cerradas del periodo (ganadas + perdidas)."""
        return _tasa(self.ganadas, self.ganadas + self.perdidas)


def cierres(qs, periodo, moneda: str = "MXN") -> Cierres:
    """Ganadas y perdidas con fecha de cierre en el periodo; los montos, solo de la moneda."""
    cerradas = qs.filter(fecha_cierre__gte=periodo.desde, fecha_cierre__lte=periodo.hasta).order_by()
    datos = cerradas.aggregate(
        ganadas=Count("pk", filter=Q(etapa__tipo=TipoEtapa.GANADA)),
        perdidas=Count("pk", filter=Q(etapa__tipo=TipoEtapa.PERDIDA)),
        monto_ganado=Sum("monto", filter=Q(etapa__tipo=TipoEtapa.GANADA, moneda=moneda)),
        monto_perdido=Sum("monto", filter=Q(etapa__tipo=TipoEtapa.PERDIDA, moneda=moneda)),
    )
    return Cierres(
        moneda, datos["ganadas"], datos["monto_ganado"] or CERO, datos["perdidas"], datos["monto_perdido"] or CERO
    )


@dataclass
class FilaMotivo:
    motivo: str
    cantidad: int
    monto: Decimal


def motivos_perdida(qs, periodo, moneda: str = "MXN") -> list[FilaMotivo]:
    """Perdidas con fecha de cierre en el periodo por motivo, de la más frecuente a la menos (a igual cantidad, por
    monto). La cantidad cuenta todas; el monto, solo la moneda."""
    perdidas = _de_tipo(qs, TipoEtapa.PERDIDA).filter(fecha_cierre__gte=periodo.desde, fecha_cierre__lte=periodo.hasta)
    filas = (
        perdidas.order_by()
        .values("motivo_perdida__nombre")
        .annotate(cantidad=Count("pk"), monto=Sum("monto", filter=Q(moneda=moneda)))
    )
    resultado = [
        FilaMotivo(f["motivo_perdida__nombre"] or "Sin motivo", f["cantidad"], f["monto"] or CERO) for f in filas
    ]
    return sorted(resultado, key=lambda f: (-f.cantidad, -f.monto, f.motivo))
