"""El Periodo y sus constructores.

Un Periodo es concreto: un mes, un trimestre, un año o un rango de fechas. Nunca una ventana móvil
de N días o N meses (regla de Chamba); los atajos («mes pasado», «este año») resuelven a un periodo
de calendario concreto y solo dejan anotado de qué atajo salieron.
"""

from dataclasses import dataclass, field, replace
from datetime import date, datetime, time, timedelta
from urllib.parse import urlencode

from django.utils import timezone

from djangom.fechas import MESES_CORTOS, fecha_corta, fin_de_mes, mismo_dia_en, nombre_mes, rango_texto, sumar_meses

from ._limites import limites, max_anios_rango

# Años que ofrecen los selectores (menú de la barra, filtro) antes del actual.
ANIOS_ATRAS = 10
# Parámetros GET que describen el periodo (con prefijo, `ult_mes`, `ult_desde`…). Los demás de la página
# viajan al cambiar de periodo, salvo la página (vuelve a la 1) y el formato de descarga.
CLAVES_PERIODO = ("periodo", "mes", "anio", "t", "desde", "hasta", "atajo")
NO_VIAJAN = frozenset({"page", "formato"})
MODOS = (("mes", "Mes"), ("trimestre", "Trimestre"), ("anio", "Año"), ("rango", "Rango"))
ATAJOS = (
    ("este_mes", "Este mes"),
    ("mes_pasado", "Mes pasado"),
    ("este_anio", "Este año"),
    ("anio_pasado", "Año pasado"),
)


class PeriodoInvalido(ValueError):
    """Periodo que no se puede construir (p. ej., un rango de más del tope de años). El mensaje se muestra tal cual."""


def trimestre_de(fecha: date) -> int:
    return (fecha.month - 1) // 3 + 1


def meses_del_trimestre(t: int) -> str:
    """'jul–sep' (con guion largo)."""
    return f"{MESES_CORTOS[3 * t - 3]}–{MESES_CORTOS[3 * t - 1]}"


def limites_de(modo: str, anio: int, n: int = 1) -> tuple[date, date]:
    """(desde, hasta) del mes `n`, del trimestre `n` o del año `anio`."""
    if modo == "mes":
        desde = date(anio, n, 1)
        return desde, fin_de_mes(desde)
    if modo == "trimestre":
        desde = date(anio, 3 * n - 2, 1)
        return desde, fin_de_mes(sumar_meses(desde, 2))
    return date(anio, 1, 1), date(anio, 12, 31)


def excede_tope(desde: date, hasta: date) -> bool:
    tope = max_anios_rango()
    return tope is not None and hasta >= sumar_meses(desde, 12 * tope)


def acotar(desde: date, hasta: date) -> tuple[date, str]:
    """Inicio de un rango pedido por el usuario: si pasa del tope, los años del tope que terminan en `hasta`, con aviso."""
    if not excede_tope(desde, hasta):
        return desde, ""
    tope = max_anios_rango()
    inicio = sumar_meses(hasta, -12 * tope) + timedelta(days=1)
    return (
        inicio,
        f"Un rango puede cubrir a lo más {tope} años: se muestra del {fecha_corta(inicio)} al {fecha_corta(hasta)}.",
    )


@dataclass(frozen=True)
class Opcion:
    """Una opción de un selector o una celda del menú de periodos."""

    valor: str
    texto: str
    on: bool = False
    url: str = ""  # en el menú de la barra: vacío = no disponible (aún no empieza)
    titulo: str = ""


@dataclass(frozen=True)
class OpcionesPeriodo:
    """Opciones de los selectores de djangom/periodo/filtro.html (mes, trimestre y año)."""

    meses: list[Opcion]
    trimestres: list[Opcion]
    anios: list[Opcion]


@dataclass(frozen=True)
class Periodo:
    """Periodo concreto: un mes, un trimestre, un año o un rango de fechas.

    `modo` es la forma ("mes" | "trimestre" | "anio" | "rango"); `abierto` marca un rango con un solo
    extremo dado: "hasta" (desde = el piso, todo lo registrado) o "desde" (termina hoy). Son lo único,
    con las fechas, que cuenta para comparar periodos.
    `atajo` dice de qué atajo de calendario salió ("mes_pasado"…). `hoy` (fecha local de la petición)
    decide en_curso / cerrado; sin él se usa la fecha local actual. `aviso` explica un ajuste (fecha
    ignorada, rango acotado). `prefijo` va antes de cada parámetro GET (`ult_mes`) y `otros` son los
    demás parámetros de la página de donde salió, para que la barra los conserve al navegar.
    """

    desde: date
    hasta: date
    modo: str  # "mes" | "trimestre" | "anio" | "rango"
    abierto: str = ""  # "" | "hasta" | "desde"
    # El atajo va aparte del modo: cimejal lo resolvía a su forma (mes_pasado es un mes que navega como mes) y
    # Creativo lo guardaba como modo "atajo"; aparte se tienen las dos cosas.
    atajo: str = field(default="", compare=False)
    aviso: str = field(default="", compare=False)
    prefijo: str = field(default="", compare=False, repr=False)
    hoy: date | None = field(default=None, compare=False, repr=False)
    otros: tuple[tuple[str, str], ...] = field(default=(), compare=False, repr=False)

    # --- Fechas ---

    @property
    def dias(self) -> int:
        return (self.hasta - self.desde).days + 1

    def contiene(self, fecha: date) -> bool:
        return self.desde <= fecha <= self.hasta

    @property
    def referencia(self) -> date:
        """El «hoy» contra el que se decide si el periodo está en curso."""
        return self.hoy or timezone.localdate()

    @property
    def en_curso(self) -> bool:
        """Contiene a hoy: sus cifras son parciales («al 30 sep»)."""
        return self.contiene(self.referencia)

    @property
    def cerrado(self) -> bool:
        """Terminó antes de hoy: sus cifras ya no cambian."""
        return self.hasta < self.referencia

    @property
    def futuro(self) -> bool:
        return self.desde > self.referencia

    @property
    def trimestre(self) -> int:
        return trimestre_de(self.desde)

    @property
    def ancla(self) -> date:
        """Fecha que se conserva al cambiar de modo: hoy si está en curso; si no, su último día
        (o el primero, si aún no empieza). Del T3 2026 en curso, «Mes» lleva al mes de hoy."""
        hoy = self.referencia
        if self.contiene(hoy):
            return hoy
        return self.hasta if self.hasta < hoy else self.desde

    @property
    def piso(self) -> date:
        """Primera fecha que acepta un filtro (min de los campos de fecha)."""
        return limites(self.referencia)[0]

    @property
    def techo(self) -> date:
        """Última fecha que acepta un filtro (max de los campos de fecha)."""
        return limites(self.referencia)[1]

    @property
    def es_mes(self) -> bool:
        """Un mes completo, venga del campo de mes o tecleado como rango (del 1 al 30 sep): se nombra y se
        compara igual que el mes elegido, para que la misma pregunta no dé dos respuestas (N24)."""
        return (
            not self.abierto
            and self.desde.day == 1
            and (self.hasta.year, self.hasta.month) == (self.desde.year, self.desde.month)
            and self.hasta == fin_de_mes(self.desde)
        )

    @property
    def es_anio(self) -> bool:
        return not self.abierto and (self.desde, self.hasta) == (
            date(self.desde.year, 1, 1),
            date(self.desde.year, 12, 31),
        )

    @property
    def mes(self) -> str:
        """'2026-10' cuando el periodo es un mes elegido (no un rango tecleado); vacío en los demás."""
        return f"{self.desde:%Y-%m}" if self.modo == "mes" else ""

    def inicio_dt(self) -> datetime:
        return timezone.make_aware(datetime.combine(self.desde, time.min))

    def fin_dt(self) -> datetime:
        """Exclusivo: el primer instante del día siguiente a `hasta`."""
        return timezone.make_aware(datetime.combine(self.hasta + timedelta(days=1), time.min))

    def meses(self) -> list[tuple[int, int]]:
        """(año, mes) de cada mes que toca el periodo, en orden."""
        resultado, a, m = [], self.desde.year, self.desde.month
        while (a, m) <= (self.hasta.year, self.hasta.month):
            resultado.append((a, m))
            a, m = (a + 1, 1) if m == 12 else (a, m + 1)
        return resultado

    # --- Textos ---

    @property
    def etiqueta(self) -> str:
        """Para títulos y migas: 'Septiembre 2026', 'T3 2026 (jul–sep)', 'Año 2026', '1 al 9 oct 2026',
        'Hasta el 30 sep 2026'."""
        # Rango con rango_texto de Creativo («1 al 9 oct 2026», el año una vez) y no el «1 sep 2026 – 9 sep 2026»
        # de cimejal: trae N24 (un mes tecleado se titula como el mes) y se lee igual en el texto corrido.
        if self.abierto == "hasta":
            return f"Hasta el {fecha_corta(self.hasta)}"
        if self.abierto == "desde":
            return f"Desde el {fecha_corta(self.desde)}"
        if self.modo == "trimestre":
            return f"T{self.trimestre} {self.desde.year} ({meses_del_trimestre(self.trimestre)})"
        if self.modo == "anio":
            return f"Año {self.desde.year}"
        if self.es_mes:
            return f"{nombre_mes(self.desde.month).capitalize()} {self.desde.year}"
        return rango_texto(self.desde, self.hasta)

    @property
    def titulo(self) -> str:
        """La etiqueta sin el detalle de meses: 'T3 2026'. En los demás modos, la etiqueta."""
        # cimejal la llamaba `nombre`; ese nombre se queda con el texto corrido de Creativo, que lo usan `frase`
        # y los comparativos (H107, N24).
        return f"T{self.trimestre} {self.desde.year}" if self.modo == "trimestre" else self.etiqueta

    @property
    def detalle(self) -> str:
        """'jul–sep' en un trimestre; vacío en los demás modos."""
        return meses_del_trimestre(self.trimestre) if self.modo == "trimestre" else ""

    @property
    def nombre(self) -> str:
        """El periodo en minúsculas para el texto corrido: «octubre 2026», «T3 2026», «2025», «1 al 9 sep 2026»."""
        if self.abierto == "hasta":
            return f"hasta el {fecha_corta(self.hasta)}"
        if self.abierto == "desde":
            return f"desde el {fecha_corta(self.desde)}"
        if self.modo == "trimestre":
            return self.titulo
        if self.es_mes:
            return f"{nombre_mes(self.desde.month)} {self.desde.year}"
        if self.es_anio:
            return str(self.desde.year)
        return rango_texto(self.desde, self.hasta)

    @property
    def frase(self) -> str:
        """El periodo con su preposición, listo para una oración: «Sin ventas en octubre 2026»,
        «12 pedidos del 1 al 9 oct 2026», «331 pedidos hasta el 30 sep 2026», «en el T3 2026»."""
        if self.abierto:
            return self.nombre
        if self.es_mes or self.es_anio:
            return f"en {self.nombre}"
        if self.modo == "trimestre":
            return f"en el {self.nombre}"
        if self.desde == self.hasta:
            return f"el {self.nombre}"
        return f"del {self.nombre}"

    @property
    def etiqueta_corte(self) -> str:
        """Con el periodo en curso, hasta dónde llegan las cifras: 'T3 2026, al 30 sep'."""
        if not self.en_curso:
            return self.etiqueta
        corte = fecha_corta(self.referencia, con_anio=self.desde.year != self.hasta.year)
        return f"{self.titulo}, al {corte}"

    @property
    def sufijo(self) -> str:
        """Para nombres de archivo: '2026-T3', '2026-09', '2026' o '2026-09-01_2026-09-30'."""
        if self.modo == "mes":
            return f"{self.desde:%Y-%m}"
        if self.modo == "trimestre":
            return f"{self.desde.year}-T{self.trimestre}"
        if self.modo == "anio":
            return f"{self.desde.year}"
        return f"{self.desde:%Y-%m-%d}_{self.hasta:%Y-%m-%d}"

    # --- Parámetros GET ---

    def clave(self, nombre: str) -> str:
        """El nombre del parámetro GET con el prefijo: 'mes' → 'ult_mes'."""
        return f"{self.prefijo}_{nombre}" if self.prefijo else nombre

    @property
    def nombres(self) -> dict[str, str]:
        """Nombres de los campos del formulario, con prefijo: `{{ periodo.nombres.desde }}` en la plantilla."""
        return {c: self.clave(c) for c in CLAVES_PERIODO}

    def parametros(self) -> list[tuple[str, str]]:
        """Los parámetros GET que reproducen el periodo (los lee periodo_de con el mismo prefijo)."""
        # Siempre con `periodo=<modo>` (cimejal): es lo único que distingue un trimestre o un año de un rango.
        # La lectura acepta también los de Creativo sin `periodo` (mes=…, desde=…, atajo=…).
        k = self.clave
        if self.modo == "mes":
            return [(k("periodo"), "mes"), (k("mes"), f"{self.desde:%Y-%m}")]
        if self.modo == "trimestre":
            return [(k("periodo"), "trimestre"), (k("anio"), str(self.desde.year)), (k("t"), str(self.trimestre))]
        if self.modo == "anio":
            return [(k("periodo"), "anio"), (k("anio"), str(self.desde.year))]
        pares = [(k("periodo"), "rango")]
        if self.abierto != "hasta":
            pares.append((k("desde"), f"{self.desde:%Y-%m-%d}"))
        if self.abierto != "desde":  # sin Hasta, al volver a leerlo termina en el hoy de ese momento
            pares.append((k("hasta"), f"{self.hasta:%Y-%m-%d}"))
        return pares

    def querystring(self) -> str:
        """'periodo=trimestre&anio=2026&t=3' (sin '?' ni los demás parámetros de la página)."""
        return urlencode(self.parametros())

    @property
    def url(self) -> str:
        """'?…' con los demás parámetros de la página y este periodo."""
        return "?" + urlencode([*self.otros, *self.parametros()])

    # --- Periodos vecinos ---

    def _derivar(self, modo: str, desde: date, hasta: date, abierto: str = "") -> "Periodo":
        """Otro periodo con el mismo hoy, prefijo y parámetros de la página (sin atajo ni aviso)."""
        return replace(self, desde=desde, hasta=hasta, modo=modo, abierto=abierto, atajo="", aviso="")

    def _desplazar(self, pasos: int) -> "Periodo | None":
        if self.modo == "mes":
            inicio = sumar_meses(self.desde.replace(day=1), pasos)
            return self._derivar("mes", *limites_de("mes", inicio.year, inicio.month))
        if self.modo == "trimestre":
            inicio = sumar_meses(date(self.desde.year, 3 * self.trimestre - 2, 1), 3 * pasos)
            return self._derivar("trimestre", *limites_de("trimestre", inicio.year, trimestre_de(inicio)))
        if self.modo == "anio":
            return self._derivar("anio", *limites_de("anio", self.desde.year + pasos))
        if self.abierto == "hasta":
            return None  # sin inicio no hay un tramo del mismo tamaño antes ni después
        salto = timedelta(days=self.dias * pasos)  # rango: el mismo número de días
        return self._derivar("rango", self.desde + salto, self.hasta + salto)

    def anterior(self) -> "Periodo | None":
        """El periodo inmediato antes, del mismo modo. None en un rango sin inicio."""
        return self._desplazar(-1)

    def siguiente(self) -> "Periodo | None":
        """El periodo inmediato después, del mismo modo. None en un rango sin inicio."""
        return self._desplazar(1)

    def mismo_en(self, anio: int) -> "Periodo":
        """El mismo periodo en otro año (comparativas por año).

        `anio` es el año del cierre; el inicio se mueve los mismos años. El último día de un mes va
        al último día de ese mes (`mismo_dia_en`): febrero completo es 1-28 o 1-29 según el año.
        Un rango sin inicio conserva el piso y mueve solo su fin.
        """
        hasta = mismo_dia_en(self.hasta, anio)
        if self.abierto == "hasta":
            return self._derivar("rango", self.desde, hasta, abierto="hasta")
        desde = mismo_dia_en(self.desde, self.desde.year + anio - self.hasta.year)
        return self._derivar(self.modo, desde, hasta)

    def cortado_al(self, fecha: date) -> "Periodo":
        """Del inicio del periodo a `fecha` (el corte de un periodo en curso), como rango."""
        corte = min(max(fecha, self.desde), self.hasta)
        return self._derivar("rango", self.desde, corte, abierto="hasta" if self.abierto == "hasta" else "")

    # --- Selectores ---

    @property
    def atajos(self) -> tuple[tuple[str, str], ...]:
        """(valor, texto) de los atajos de calendario, para el select del filtro."""
        return ATAJOS

    def anios_disponibles(self) -> list[int]:
        """Años de los selectores, del más reciente al más viejo: el actual y ANIOS_ATRAS atrás (sin bajar del
        piso), más el del periodo."""
        hoy = self.referencia
        anios = set(range(max(self.piso.year, hoy.year - ANIOS_ATRAS), hoy.year + 1)) | {self.ancla.year}
        return sorted(anios, reverse=True)

    @property
    def opciones(self) -> OpcionesPeriodo:
        """Mes, trimestre y año preseleccionados en el ancla (djangom/periodo/filtro.html)."""
        ancla = self.ancla
        return OpcionesPeriodo(
            meses=[Opcion(str(m), nombre_mes(m).capitalize(), m == ancla.month) for m in range(1, 13)],
            trimestres=[
                Opcion(str(t), f"T{t} ({meses_del_trimestre(t)})", t == trimestre_de(ancla)) for t in range(1, 5)
            ],
            anios=[Opcion(str(a), str(a), a == ancla.year) for a in self.anios_disponibles()],
        )

    @property
    def barra(self):
        """La barra de periodo (djangom/periodo/barra.html) con los parámetros de donde salió."""
        from ._barra import barra_periodo

        return barra_periodo(self)


def periodo_mes(anio: int, mes: int, hoy: date | None = None) -> Periodo:
    return Periodo(*limites_de("mes", anio, mes), "mes", hoy=hoy)


def periodo_trimestre(anio: int, t: int, hoy: date | None = None) -> Periodo:
    if not 1 <= t <= 4:
        raise PeriodoInvalido(f"El trimestre va de 1 a 4 (llegó {t}).")
    return Periodo(*limites_de("trimestre", anio, t), "trimestre", hoy=hoy)


def periodo_anio(anio: int, hoy: date | None = None) -> Periodo:
    return Periodo(*limites_de("anio", anio), "anio", hoy=hoy)


def periodo_rango(desde: date, hasta: date, hoy: date | None = None) -> Periodo:
    """Rango de fechas (en cualquier orden). Más del tope de años es PeriodoInvalido."""
    if hasta < desde:
        desde, hasta = hasta, desde
    if excede_tope(desde, hasta):
        raise PeriodoInvalido(
            f"Un rango puede cubrir a lo más {max_anios_rango()} años "
            f"(del {fecha_corta(desde)} al {fecha_corta(hasta)} se pasa)."
        )
    return Periodo(desde, hasta, "rango", hoy=hoy)


def periodo_atajo(atajo: str, hoy: date | None = None) -> Periodo:
    """El periodo de calendario de un atajo (este_mes, mes_pasado, este_anio, anio_pasado). Uno desconocido es este_mes."""
    referencia = hoy or timezone.localdate()
    if atajo == "mes_pasado":
        anterior = referencia.replace(day=1) - timedelta(days=1)
        return replace(periodo_mes(anterior.year, anterior.month, hoy), atajo=atajo)
    if atajo == "este_anio":
        return replace(periodo_anio(referencia.year, hoy), atajo=atajo)
    if atajo == "anio_pasado":
        return replace(periodo_anio(referencia.year - 1, hoy), atajo=atajo)
    return replace(periodo_mes(referencia.year, referencia.month, hoy), atajo="este_mes")
