"""La tabla que se exporta, definida una sola vez: columnas con tipo, filas y totales. Sin modelos ni motor de reportes.

La misma `Tabla` sale a Excel (tipos reales de celda) y a PDF (texto legible). Las filas pueden ser diccionarios (por
`Columna.clave`), secuencias (en el orden de `Tabla.columnas`) u objetos (atributo `clave`).
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from itertools import islice

from django.utils import timezone

from djangom.conf import ajuste
from djangom.fechas import fecha_corta

TIPOS = ("texto", "entero", "decimal", "dinero", "porcentaje", "fecha", "fecha_hora")
NUMERICOS = ("entero", "decimal", "dinero", "porcentaje")
ALINEACIONES = ("izquierda", "centro", "derecha")
# Decimales por defecto de cada tipo; el porcentaje va como fracción (0.25 → 25%).
DECIMALES = {"decimal": 2, "dinero": 2, "porcentaje": 0}
VACIO = "Sin registros."
# Tope de filas por tabla (DJANGOM["EXPORTAR_MAX_FILAS"]): con más, el archivo lleva las primeras y un aviso.
MAX_FILAS = 50_000
# Filas por trozo al iterar el queryset de un export (`qs.iterator(chunk_size=CHUNK_EXPORTE)`): sin la caché del
# queryset, sus instancias no siguen vivas mientras se escribe el archivo. Banco de carga, 2026-10-31: 30 mil ventas
# pasaron de 220 MB de pico a 52 MB; con la caché, el worker de gunicorn crecía hasta 1 GB tras varias descargas.
CHUNK_EXPORTE = 2000


@dataclass(frozen=True)
class Columna:
    """Una columna: `ancho` en caracteres de Excel (None: según el contenido); `alineacion` vacía: los números a la
    derecha y lo demás a la izquierda."""

    clave: str
    titulo: str
    tipo: str = "texto"
    ancho: float | None = None
    alineacion: str = ""
    decimales: int | None = None
    envolver: bool = False  # texto largo que ocupa varias líneas
    excel: bool = True
    pdf: bool = True

    def __post_init__(self):
        if self.tipo not in TIPOS:
            raise ValueError(f"Tipo de columna desconocido: {self.tipo!r} (válidos: {', '.join(TIPOS)})")
        if self.alineacion and self.alineacion not in ALINEACIONES:
            raise ValueError(f"Alineación desconocida: {self.alineacion!r} (válidas: {', '.join(ALINEACIONES)})")
        if self.ancho is not None and self.ancho <= 0:
            raise ValueError(f"El ancho de la columna {self.clave!r} debe ser positivo")
        if self.decimales is not None and self.decimales < 0:
            raise ValueError(f"Los decimales de la columna {self.clave!r} no pueden ser negativos")

    @property
    def numerica(self) -> bool:
        return self.tipo in NUMERICOS

    @property
    def lugares(self) -> int:
        return self.decimales if self.decimales is not None else DECIMALES.get(self.tipo, 0)

    @property
    def alinear(self) -> str:
        return self.alineacion or ("derecha" if self.numerica else "izquierda")


@dataclass(frozen=True)
class Metadatos:
    """Quién y cuándo generó el archivo, y con qué filtros: hoja «Metadatos» del Excel y encabezado del PDF."""

    por: str = ""
    generado: datetime | None = None
    filtros: Mapping[str, str] | Sequence[tuple[str, str]] = ()

    @property
    def cuando(self) -> datetime:
        return _local(self.generado or timezone.now())

    @property
    def pares(self) -> list[tuple[str, str]]:
        filtros = self.filtros.items() if isinstance(self.filtros, Mapping) else self.filtros
        return [(str(k), str(v)) for k, v in filtros]

    @property
    def texto(self) -> str:
        """'Generado el 16 oct 2026 a las 14:05 por Ana López'."""
        cuando = self.cuando
        texto = f"Generado el {fecha_corta(cuando.date())} a las {cuando:%H:%M}"
        return f"{texto} por {self.por}" if self.por else texto


@dataclass
class Tabla:
    """`periodo` es un `djangom.periodo.Periodo` (su etiqueta es el subtítulo si no se da otro, y su sufijo va en el
    nombre del archivo). `vacio` es el aviso de una tabla sin filas; `hoja`, el nombre de la hoja de Excel.

    `max_filas` (o DJANGOM["EXPORTAR_MAX_FILAS"], 50 mil) es el tope: de las filas se toman esas y, si había más,
    `cortada` queda en True y `aviso_de_corte` va en el archivo (arriba del encabezado del Excel, en su hoja de
    metadatos y en el PDF). Banco de carga 2026-10-31: sin tope, 3 años de movimientos se armaban enteros en memoria.
    """

    titulo: str
    columnas: Sequence[Columna]
    filas: Iterable = ()
    subtitulo: str = ""
    periodo: object = None
    totales: Mapping | Sequence | None = None
    nota: str = ""
    vacio: str = VACIO
    hoja: str = ""
    max_filas: int | None = None
    cortada: bool = field(init=False, default=False)
    _indices: dict = field(init=False, repr=False)

    def __post_init__(self):
        self.columnas = list(self.columnas)
        tope = self.tope
        self.filas = list(islice(self.filas, tope + 1))
        if len(self.filas) > tope:
            del self.filas[tope:]
            self.cortada = True
        if not self.columnas:
            raise ValueError(f"La tabla {self.titulo!r} no tiene columnas")
        self._indices = {}
        for i, columna in enumerate(self.columnas):
            if columna.clave in self._indices:
                raise ValueError(f"Columna repetida en la tabla {self.titulo!r}: {columna.clave!r}")
            self._indices[columna.clave] = i

    @property
    def tope(self) -> int:
        return int(self.max_filas if self.max_filas is not None else ajuste("EXPORTAR_MAX_FILAS", MAX_FILAS))

    @property
    def aviso_de_corte(self) -> str:
        if not self.cortada:
            return ""
        return f"Solo van las primeras {self.tope:,} filas: acota los filtros o el periodo para exportar el resto."

    @property
    def texto_periodo(self) -> str:
        return self.subtitulo or getattr(self.periodo, "etiqueta", "") or ""

    def columnas_de(self, destino: str) -> list[Columna]:
        """Las columnas que van a 'excel' o a 'pdf'."""
        return [c for c in self.columnas if getattr(c, destino)]

    def valor(self, fila, columna: Columna):
        """El valor crudo de una columna en una fila (diccionario, secuencia u objeto)."""
        if fila is None:
            return None
        if isinstance(fila, Mapping):
            return fila.get(columna.clave)
        if isinstance(fila, Sequence) and not isinstance(fila, (str, bytes)):
            indice = self._indices[columna.clave]
            return fila[indice] if indice < len(fila) else None
        return getattr(fila, columna.clave, None)

    def total(self, columna: Columna):
        return self.valor(self.totales, columna)


def lista_de_tablas(tablas: Tabla | Sequence[Tabla]) -> list[Tabla]:
    """Una tabla o varias, como lista; ninguna es un error (un archivo sin hojas no se abre)."""
    lista = [tablas] if isinstance(tablas, Tabla) else list(tablas)
    if not lista:
        raise ValueError("No hay tablas que exportar")
    return lista


def _local(valor: datetime) -> datetime:
    """Hora local sin zona (openpyxl no acepta zona y el texto se lee en la hora del CRM)."""
    return timezone.localtime(valor).replace(tzinfo=None) if timezone.is_aware(valor) else valor


def normalizar(valor, columna: Columna):
    """El valor que va a la celda: hora local, fechas como fecha, sí/no, vacío como None."""
    if valor is None or valor == "":
        return None
    if isinstance(valor, bool):
        return "Sí" if valor else "No"
    if isinstance(valor, datetime):
        valor = _local(valor)
        return valor.date() if columna.tipo == "fecha" else valor
    return valor


def _numero(valor, lugares: int) -> str:
    return f"{valor:,.{lugares}f}"


def texto(valor, columna: Columna) -> str:
    """El valor legible (PDF y anchos de Excel): '1,234', '$1,234.50', '25%', '17 sep 2026', '17 sep 2026 14:05'."""
    return texto_normalizado(normalizar(valor, columna), columna)


def texto_normalizado(valor, columna: Columna) -> str:
    """`texto` de un valor que ya pasó por `normalizar`: el Excel normaliza una vez y de ahí saca celda y ancho."""
    if valor is None:
        return ""
    if isinstance(valor, datetime):
        return f"{fecha_corta(valor.date())} {valor:%H:%M}"
    if isinstance(valor, date):
        return fecha_corta(valor)
    if isinstance(valor, (int, float, Decimal)):
        if columna.tipo == "porcentaje":
            return f"{_numero(100 * valor, columna.lugares)}%"
        if columna.tipo == "dinero":
            signo = "-" if valor < 0 else ""
            return f"{signo}{ajuste('EXPORTAR_MONEDA', '$')}{_numero(abs(valor), columna.lugares)}"
        if columna.tipo == "entero":
            return _numero(round(valor), 0)
        if columna.tipo == "decimal":
            return _numero(valor, columna.lugares)
    return str(valor)
