"""Lo que acompaña a la tabla: indicadores con su comparación y la gráfica declarada."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from django.utils.safestring import SafeString, mark_safe

from djangom import formato as fmt
from djangom import graficas

FORMATOS = ("cantidad", "dinero", "porcentaje", "texto")
TIPOS_GRAFICA = ("columnas", "barras")
CUATRO = Decimal("0.0001")


def cambio_relativo(actual, anterior) -> Decimal | None:
    """(actual - anterior) / |anterior| a cuatro decimales. None sin base: contra cero no hay por ciento que signifique
    algo. El valor absoluto hace que pasar de -100 a -50 se lea como mejora."""
    actual, anterior = fmt.a_decimal(actual), fmt.a_decimal(anterior)
    if actual is None or not anterior:
        return None
    return ((actual - anterior) / abs(anterior)).quantize(CUATRO, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class Indicador:
    """`valor` es lo que se muestra. `anterior`, contra qué se compara. `comparable`, el valor del mismo tramo que
    `anterior` si no es igual a `valor` (el periodo va a medias); `Contexto.indicador` los calcula los tres.

    `cambio` es relativo, salvo en formato porcentaje: de 10 % a 12 % es «+2 pts», no «+20 %»."""

    clave: str
    titulo: str
    valor: object
    formato: str = "cantidad"
    anterior: object = None
    comparable: object = None
    moneda: str = fmt.MONEDA_LOCAL
    decimales: int = 2
    nota: str = ""

    def __post_init__(self):
        if self.formato not in FORMATOS:
            raise ValueError(f"Formato desconocido: {self.formato!r} (válidos: {', '.join(FORMATOS)})")

    def _texto(self, valor) -> str:
        if self.formato == "dinero":
            return fmt.dinero(valor, self.moneda)
        if self.formato == "porcentaje":
            return fmt.porcentaje(valor, self.decimales)
        if self.formato == "cantidad":
            return fmt.cantidad(valor)
        return fmt.VACIO if valor in (None, "") else str(valor)

    @property
    def texto(self) -> str:
        return self._texto(self.valor)

    @property
    def texto_anterior(self) -> str:
        return "" if self.anterior is None else self._texto(self.anterior)

    @property
    def _base(self):
        return self.valor if self.comparable is None else self.comparable

    @property
    def cambio(self) -> Decimal | None:
        if self.formato == "porcentaje":
            base, anterior = fmt.a_decimal(self._base), fmt.a_decimal(self.anterior)
            return None if base is None or anterior is None else base - anterior
        return cambio_relativo(self._base, self.anterior)

    @property
    def tendencia(self) -> str:
        """«sube», «baja», «igual» o vacío si no hay con qué comparar. Si subir es bueno lo decide cada interfaz."""
        cambio = self.cambio
        if cambio is None:
            return ""
        return "sube" if cambio > 0 else "baja" if cambio < 0 else "igual"

    @property
    def texto_cambio(self) -> str:
        cambio = self.cambio
        if cambio is None:
            return ""
        signo = "+" if cambio > 0 else "-" if cambio < 0 else ""
        if self.formato == "porcentaje":
            return f"{signo}{fmt.cifra(abs(cambio) * 100, 0, self.decimales)} pts"
        return f"{signo}{fmt.porcentaje(abs(cambio), 1)}"

    def como_dict(self) -> dict:
        return {
            "clave": self.clave,
            "titulo": self.titulo,
            "valor": self.valor,
            "texto": self.texto,
            "comparable": self.comparable,
            "anterior": self.anterior,
            "texto_anterior": self.texto_anterior,
            "cambio": self.cambio,
            "texto_cambio": self.texto_cambio,
            "tendencia": self.tendencia,
            "nota": self.nota,
        }


@dataclass(frozen=True)
class Grafica:
    """`datos`: [(etiqueta, valor)] en `columnas`; (etiqueta, valor[, texto]) o `graficas.Fila` en `barras`.
    `formato` da el texto de cada valor. Sin datos no se dibuja."""

    titulo: str
    datos: Sequence
    tipo: str = "columnas"
    formato: Callable[[object], str] | None = None
    nota: str = ""

    def __post_init__(self):
        if self.tipo not in TIPOS_GRAFICA:
            raise ValueError(f"Tipo de gráfica desconocido: {self.tipo!r} (válidos: {', '.join(TIPOS_GRAFICA)})")

    def _filas(self) -> list[graficas.Fila]:
        return [d if isinstance(d, graficas.Fila) else graficas.Fila(*d) for d in self.datos]

    @property
    def pares(self) -> list[tuple[str, object]]:
        """(etiqueta, valor) de cada dato: lo que recibe un agente y la hoja de datos del Excel."""
        return [(f.etiqueta, f.valor) for f in self._filas()]

    def svg(self, ancho: int) -> SafeString:
        if not self.datos:
            return mark_safe("")
        if self.tipo == "columnas":
            return graficas.columnas(self.pares, self.formato or graficas.numero, titulo=self.titulo, ancho=ancho)
        filas = self._filas()
        if self.formato:
            filas = [
                graficas.Fila(f.etiqueta, f.valor, f.texto or self.formato(f.valor), f.color, f.url) for f in filas
            ]
        return graficas.barras(filas, titulo=self.titulo, ancho=ancho)

    def adaptable(self) -> SafeString:
        """La de pantalla, una por lienzo (pide graficas.css)."""
        if self.tipo == "barras":
            familia, lienzos = "medios", graficas.LIENZOS_MEDIOS
        else:
            familia, lienzos = "anchos", graficas.LIENZOS_ANCHOS
        return graficas.adaptable(familia, [(a, self.svg(a)) for a in lienzos])
