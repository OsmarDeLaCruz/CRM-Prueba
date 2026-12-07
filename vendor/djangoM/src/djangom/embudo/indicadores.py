"""Indicadores del embudo, sobre el queryset de oportunidades que el usuario ve (`permisos.visibles`).

Definiciones (cada una en una sola función; la plantilla y la exportación no recalculan nada):

- Pronóstico de un mes = ganado + ponderado. Ganado: Σ monto de las ganadas con `fecha_cierre` en el mes.
  Ponderado: Σ ponderado(monto, probabilidad) de las abiertas con `cierre_estimado` en el mes, cada una redondeada
  a centavos antes de sumar (models.ponderado). Solo cuenta la moneda pedida: sumar pesos y dólares no es un número.
- Embudo de hoy: las abiertas por etapa (cantidad, monto y ponderado). Es una foto, no un flujo del periodo:
  cimejal (hallazgo 1 de sus indicadores) mezclaba las afiliaciones del periodo como una etapa más del embudo.
- Conversión: la cohorte de oportunidades creadas en el periodo. Una llegó a una etapa abierta si estuvo en ella o
  en una abierta de orden mayor (según la bitácora y su etapa actual; la de entrada la cuentan todas), y a «Ganadas»
  si hoy está ganada. La tasa de cada paso es contra el paso anterior; la de creada → ganada, contra las creadas.
- Tiempo en cada etapa: de los pasos de la bitácora (`estado="etapa"`), cada estancia que terminó dura de su
  llegada al siguiente paso; con periodo, cuentan las estancias que terminaron en él. La que sigue en curso no
  cuenta: todavía no se sabe cuánto va a durar.

Todo se agrega en la base (banco de carga 2026-10-31: con 10 mil oportunidades y 40 mil pasos, leer la historia
entera y sumar en Python costaba segundos por petición). El ponderado se redondea por fila en SQL con aritmética
de enteros en centavos, para que SQLite (que guarda los decimales como flotantes) dé lo mismo que Postgres.
- Cierres y motivos: ganadas y perdidas por `fecha_cierre` en el periodo, que es la del último cierre (una
  reabierta y vuelta a cerrar se cerró esa vez, como el cancelado de Creativo).
"""

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from django.contrib.contenttypes.models import ContentType
from django.db.models import (
    BigIntegerField,
    Case,
    CharField,
    Count,
    DurationField,
        ExpressionWrapper,
    F,
    IntegerField,
    Max,
    OuterRef,
    Q,
    Subquery,
    Sum,
    Value,
    When,
    Window,
)  # fmt: skip
from django.db.models.functions import Cast, Coalesce, ExtractMonth, ExtractYear, Floor, Greatest, Lead, Round
from django.utils import timezone

from djangom.auditoria.models import Registro
from djangom.fechas import nombre_mes

from .models import Etapa, Oportunidad, TipoEtapa

CERO = Decimal("0.00")
CENTAVOS = Decimal("0.01")
ESTADO = "etapa"
DIGITOS = r"^[0-9]+$"  # un paso de etapa guarda la pk de la etapa; otro valor no es un paso (antes: str.isdigit)


def _centavos():
    """El monto en centavos enteros: sumarlos es exacto también en SQLite, donde Sum("monto") suma flotantes."""
    return Cast(Round(F("monto") * Value(100)), BigIntegerField())


def _centavos_ponderados():
    """Expresión por fila: ponderado(monto, probabilidad) en centavos enteros, con el mismo redondeo que
    models.ponderado (medio hacia arriba; el monto nunca es negativo). La probabilidad es la de una abierta: la
    escrita o la de la etapa (probabilidad_de)."""
    centavos = _centavos()
    probabilidad = Coalesce(F("probabilidad"), F("etapa__probabilidad"), Value(0), output_field=IntegerField())
    medio = ExpressionWrapper((centavos * probabilidad + Value(50)) / Value(100), output_field=BigIntegerField())
    return Cast(Floor(medio), BigIntegerField())


def _de_centavos(valor) -> Decimal:
    return (Decimal(int(valor or 0)) / 100).quantize(CENTAVOS)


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
    por_mes = (
        del_periodo.annotate(dm_anio=ExtractYear("cierre_estimado"), dm_mes=ExtractMonth("cierre_estimado"))
        .values("dm_anio", "dm_mes")
        .annotate(dm_centavos=Sum(_centavos_ponderados()), dm_bruto=Sum(_centavos()), dm_n=Count("pk"))
    )
    for f in por_mes:
        fila = meses[(f["dm_anio"], f["dm_mes"])]
        fila.ponderado, fila.bruto, fila.abiertas = (
            _de_centavos(f["dm_centavos"]),
            _de_centavos(f["dm_bruto"]),
            f["dm_n"],
        )
    ganadas = _de_tipo(qs, TipoEtapa.GANADA).filter(fecha_cierre__gte=periodo.desde, fecha_cierre__lte=periodo.hasta)
    por_mes = (
        ganadas.annotate(dm_anio=ExtractYear("fecha_cierre"), dm_mes=ExtractMonth("fecha_cierre"))
        .values("dm_anio", "dm_mes")
        .annotate(dm_monto=Sum(_centavos()), dm_n=Count("pk"))
    )
    for f in por_mes:
        fila = meses[(f["dm_anio"], f["dm_mes"])]
        fila.ganado, fila.ganadas = _de_centavos(f["dm_monto"]), f["dm_n"]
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
    en_moneda = Q(moneda=moneda)
    por_etapa = (
        _de_tipo(qs, TipoEtapa.ABIERTA)
        .order_by()
        .values("etapa_id")
        .annotate(
            dm_n=Count("pk"),
            dm_otras=Count("pk", filter=~en_moneda),
            dm_monto=Sum(_centavos(), filter=en_moneda),
            dm_centavos=Sum(_centavos_ponderados(), filter=en_moneda),
        )
    )
    for f in por_etapa:
        fila = filas.get(f["etapa_id"])
        if fila is None:  # una etapa desactivada con oportunidades todavía dentro: no es columna del embudo
            continue
        fila.cantidad, fila.monto, fila.ponderado = (
            f["dm_n"],
            _de_centavos(f["dm_monto"]),
            _de_centavos(f["dm_centavos"]),
        )
        otras += f["dm_otras"]
    return EmbudoHoy(moneda, list(filas.values()), otras)


def _pasos():
    """Los pasos de etapa de las oportunidades en la bitácora (los de valor no numérico no son pasos)."""
    return Registro.objects.filter(
        content_type=ContentType.objects.get_for_model(Oportunidad), estado_campo=ESTADO, estado_valor__regex=DIGITOS
    ).order_by()


def _alcance(entrada: int):
    """Por oportunidad: el orden más alto de una etapa abierta en la que estuvo (pasos de la bitácora o su etapa
    actual), o el de la etapa de entrada si es mayor. Una ganada se resuelve aparte: llegó a todas.

    El orden de cada etapa abierta va como CASE sobre el valor del paso: un solo recorrido de los pasos de la
    oportunidad por el índice dm_auditoria_pasos, en vez de un EXISTS por oportunidad y etapa (banco de carga,
    2026-10-31: la conversión del año pasó de 29 a 10 ms con 3,700 creadas).
    """
    ordenes = dict(Etapa.objects.filter(tipo=TipoEtapa.ABIERTA).values_list("pk", "orden"))
    entrada = Value(entrada, output_field=IntegerField())
    actual = Case(When(etapa__tipo=TipoEtapa.ABIERTA, then=F("etapa__orden")), default=entrada)
    if not ordenes:
        return Greatest(entrada, actual, output_field=IntegerField())
    orden_del_paso = Case(
        *[When(estado_valor=str(pk), then=Value(orden)) for pk, orden in ordenes.items()], output_field=IntegerField()
    )
    mas_alta = (
        _pasos()
        .filter(object_id=Cast(OuterRef("pk"), CharField()), estado_valor__in=[str(pk) for pk in ordenes])
        .values("object_id")
        .annotate(dm_orden=Max(orden_del_paso))
        .values("dm_orden")
    )
    return Greatest(entrada, actual, Coalesce(Subquery(mas_alta[:1]), entrada), output_field=IntegerField())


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
    abiertas = list(Etapa.objects.filter(activa=True, tipo=TipoEtapa.ABIERTA).order_by("orden", "pk"))
    entrada = abiertas[0].orden if abiertas else 0
    # Una fila por (tipo de la etapa actual, alcance): a lo más tantas como etapas, sin importar la cohorte.
    grupos = list(
        cohorte.annotate(dm_alcance=_alcance(entrada)).values("etapa__tipo", "dm_alcance").annotate(n=Count("pk"))
    )
    resultado = Conversion(creadas=sum(g["n"] for g in grupos))
    if not grupos:
        return resultado
    alcance = []  # (alcance, cuántas)
    for g in grupos:
        if g["etapa__tipo"] == TipoEtapa.GANADA:
            resultado.ganadas += g["n"]
        elif g["etapa__tipo"] == TipoEtapa.PERDIDA:
            resultado.perdidas += g["n"]
        else:
            resultado.abiertas += g["n"]
        alcance.append((float("inf") if g["etapa__tipo"] == TipoEtapa.GANADA else g["dm_alcance"], g["n"]))
    anterior = None
    for etapa in abiertas:
        n = sum(cuantas for a, cuantas in alcance if a >= etapa.orden)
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
    if not abiertas:
        return []
    # Cada paso empieza una estancia que termina en el siguiente paso de la misma oportunidad (LEAD por (fecha, pk)),
    # en una sola pasada ordenada por el índice dm_auditoria_pasos. Antes era una subconsulta correlacionada por paso
    # que Postgres evaluaba cuatro veces por fila (banco de carga, 2026-10-31: el año en curso, 12 mil estancias,
    # pasó de 230 a 30 ms). Filtrar oportunidades (las visibles, las que tienen un paso en el periodo) o los pasos
    # posteriores al periodo antes de la ventana no cambia el LEAD de los que quedan: se quitan particiones enteras
    # o colas; lo que depende del paso siguiente (la
    # salida en el periodo, la misma etapa) se filtra después. Django no agrupa sobre una ventana, pero sí agrega:
    # un Sum y un Count filtrados por etapa.
    orden = [F("fecha").asc(), F("pk").asc()]

    def siguiente(campo):
        return Window(Lead(campo), partition_by=F("object_id"), order_by=orden)

    claves = qs.order_by().annotate(dm_clave=Cast("pk", CharField())).values("dm_clave")
    pasos = _pasos().filter(object_id__in=claves)
    if periodo is not None:
        en_periodo = _pasos().filter(fecha__gte=periodo.inicio_dt(), fecha__lt=periodo.fin_dt())
        pasos = pasos.filter(fecha__lt=periodo.fin_dt(), object_id__in=en_periodo.values("object_id"))
    estancias = pasos.annotate(
        dm_siguiente=siguiente("estado_valor"),
        dm_salida=siguiente("fecha"),
        dm_duracion=ExpressionWrapper(siguiente("fecha") - F("fecha"), output_field=DurationField()),
    ).filter(dm_salida__isnull=False)
    if periodo is not None:
        estancias = estancias.filter(dm_salida__gte=periodo.inicio_dt())
    estancias = estancias.exclude(dm_siguiente=F("estado_valor"))  # un paso a la misma etapa no termina la estancia
    sumas = {}
    for etapa in abiertas:
        de_etapa = Q(estado_valor=str(etapa.pk))
        sumas[f"t{etapa.pk}"] = Sum("dm_duracion", filter=de_etapa)
        sumas[f"n{etapa.pk}"] = Count("pk", filter=de_etapa)
    datos = estancias.aggregate(**sumas)
    totales = {e.pk: (datos[f"t{e.pk}"], datos[f"n{e.pk}"]) for e in abiertas}
    resultado = []
    for etapa in abiertas:
        total, n = totales.get(etapa.pk, (None, 0))
        promedio = round(total.total_seconds() / 86400 / n, 1) if n else None
        resultado.append(TiempoEtapa(etapa, promedio, n))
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
