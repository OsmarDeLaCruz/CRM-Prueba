"""El cálculo de una nota de crédito, puro y con casos dorados: cuánto de cada monto de una partida acredita una cantidad.

Se prorratea lo acumulado, no cada nota: lo acreditado hasta ahora es `redondear(monto × cantidad acumulada / cantidad
vendida)` y la nota es eso menos lo ya acreditado. Cada monto (importe, descuento, base e importe de cada impuesto) se
prorratea por separado desde lo que la partida guardó, así que devolver en varias veces llega exacto al monto vendido, sin
centavos sobrantes, en cualquier orden y aunque se cancele una nota intermedia. Un monto de la nota nunca es negativo: si tras
cancelar una intermedia lo ya acreditado va adelante de la proporción, la nota pone cero y la que sigue se empareja. Lo
acreditado nunca pasa del monto vendido, así que la última todavía llega exacto.

Con VENTAS_REDONDEO = «documento» la suma de las partidas puede diferir del documento por centavos: la nota que acredita
todo lo que quedaba cierra contra los totales de la venta y deja esa diferencia en el último impuesto que la aguante. Si
ninguna partida de esa nota lleva uno (solo exentas o a tasa 0), la diferencia queda solo en el encabezado, como en el
documento, cuyas partidas tampoco suman su total.

shortcut: si lo acreditado ya va un centavo arriba del impuesto del documento y la nota que cierra no tiene dónde restarlo, su
encabezado pone cero en vez de un negativo y `total` difiere de sus sumandos por ese centavo. Mejorarlo con `cfdi`, si el
PAC rechaza ese egreso.
"""

from dataclasses import dataclass, replace
from decimal import Decimal

from django.core.exceptions import ValidationError

from djangom.impuestos.calculo import redondear

CERO = Decimal("0")
TRASLADO = "traslado"
RETENCION = "retencion"


@dataclass(frozen=True)
class Impuesto:
    """Un impuesto de una partida. `importe` None: exento. `tasa` como texto, vacía si no tiene."""

    tipo: str
    impuesto: str
    tipo_factor: str
    tasa: str
    base: Decimal
    importe: Decimal | None

    @property
    def llave(self) -> tuple:
        return (self.tipo, self.impuesto, self.tipo_factor, self.tasa)

    def como_dict(self) -> dict:
        return {
            "tipo": self.tipo, "impuesto": self.impuesto, "tipo_factor": self.tipo_factor, "tasa": self.tasa,
            "base": str(self.base), "importe": None if self.importe is None else str(self.importe),
        }  # fmt: skip

    @classmethod
    def de_dict(cls, datos: dict) -> "Impuesto":
        importe = datos["importe"]
        return cls(
            datos["tipo"], datos["impuesto"], datos["tipo_factor"], datos["tasa"], Decimal(datos["base"]),
            None if importe is None else Decimal(importe),
        )  # fmt: skip


@dataclass(frozen=True)
class Renglon:
    """Los montos de una partida: lo vendido, lo ya acreditado o lo que acredita una nota."""

    cantidad: Decimal = CERO
    importe: Decimal = CERO
    descuento: Decimal = CERO
    impuestos: tuple[Impuesto, ...] = ()

    def _suma(self, tipo: str) -> Decimal:
        return sum((i.importe or CERO for i in self.impuestos if i.tipo == tipo), CERO)

    @property
    def traslados(self) -> Decimal:
        return self._suma(TRASLADO)

    @property
    def retenciones(self) -> Decimal:
        return self._suma(RETENCION)

    @property
    def total(self) -> Decimal:
        return self.importe - self.descuento + self.traslados - self.retenciones


@dataclass(frozen=True)
class Totales:
    subtotal: Decimal = CERO
    descuento: Decimal = CERO
    traslados: Decimal = CERO
    retenciones: Decimal = CERO
    total: Decimal = CERO


@dataclass(frozen=True)
class NotaCalculada:
    renglones: dict
    totales: Totales


def acumular(renglones) -> Renglon:
    """Lo que suman las notas anteriores de una partida."""
    cantidad = importe = descuento = CERO
    impuestos: dict[tuple, Impuesto] = {}
    for r in renglones:
        cantidad, importe, descuento = cantidad + r.cantidad, importe + r.importe, descuento + r.descuento
        for i in r.impuestos:
            previo = impuestos.get(i.llave)
            if previo is None:
                impuestos[i.llave] = i
            else:
                suma = None if i.importe is None else (previo.importe or CERO) + i.importe
                impuestos[i.llave] = replace(previo, base=previo.base + i.base, importe=suma)
    return Renglon(cantidad, importe, descuento, tuple(impuestos.values()))


def prorratear(vendido: Renglon, ya: Renglon, cantidad: Decimal, decimales: int = 2) -> Renglon:
    """Lo que acredita `cantidad` más de una partida de la que ya se acreditó `ya`. ValidationError si se pasa."""
    acumulada = ya.cantidad + cantidad
    if cantidad <= 0:
        raise ValidationError("La cantidad a acreditar debe ser mayor que cero.")
    if acumulada > vendido.cantidad:
        raise ValidationError(f"Solo quedan {(vendido.cantidad - ya.cantidad).normalize():f} por acreditar.")

    def parte(monto: Decimal, previo: Decimal) -> Decimal:
        return max(redondear(monto * acumulada / vendido.cantidad, decimales) - previo, CERO)

    previos = {i.llave: i for i in ya.impuestos}
    impuestos = []
    for i in vendido.impuestos:
        previo = previos.get(i.llave)
        impuestos.append(replace(
            i, base=parte(i.base, previo.base if previo else CERO),
            importe=None if i.importe is None else parte(i.importe, (previo.importe or CERO) if previo else CERO),
        ))  # fmt: skip
    return Renglon(
        cantidad, parte(vendido.importe, ya.importe), parte(vendido.descuento, ya.descuento), tuple(impuestos)
    )


def _sumar(renglones) -> Totales:
    lista = list(renglones)
    return Totales(
        sum((r.importe for r in lista), CERO), sum((r.descuento for r in lista), CERO),
        sum((r.traslados for r in lista), CERO), sum((r.retenciones for r in lista), CERO),
        sum((r.total for r in lista), CERO),
    )  # fmt: skip


def _absorber(renglones: dict, tipo: str, diferencia: Decimal) -> None:
    """Deja `diferencia` en el último impuesto de ese tipo que la aguante, para que las partidas sumen lo que el documento.
    Uno con importe en cero (exento o tasa 0) no causó el centavo, y ninguno queda negativo. Si no hay, no se toca nada."""
    if not diferencia:
        return
    for llave in reversed(list(renglones)):
        impuestos = list(renglones[llave].impuestos)
        for n in range(len(impuestos) - 1, -1, -1):
            importe = impuestos[n].importe
            if impuestos[n].tipo == tipo and importe and importe + diferencia >= 0:
                impuestos[n] = replace(impuestos[n], importe=impuestos[n].importe + diferencia)
                renglones[llave] = replace(renglones[llave], impuestos=tuple(impuestos))
                return


def calcular_nota(vendidos: dict, ya: dict, cantidades: dict, *, documento: Totales, acreditado: Totales,
                  decimales: int = 2) -> NotaCalculada:  # fmt: skip
    """La nota completa. `vendidos` y `ya`: {llave: Renglon}; `cantidades`: {llave: cuánto se acredita ahora};
    `documento` y `acreditado`: los totales de la venta y lo que suman sus notas anteriores.

    ValidationError con la llave `cantidad_<llave>` en la partida que se pasa, o si la nota saldría negativa: una cantidad
    tan chica que al redondear solo alcanza a la retención."""
    errores, renglones = {}, {}
    for llave, cantidad in cantidades.items():
        try:
            renglones[llave] = prorratear(vendidos[llave], ya.get(llave, Renglon()), cantidad, decimales)
        except ValidationError as error:
            errores[f"cantidad_{llave}"] = error.messages
            continue
        if renglones[llave].total < 0:
            errores[f"cantidad_{llave}"] = ["La cantidad es demasiado chica para acreditarla."]
    if errores:
        raise ValidationError(errores)
    queda = documento.total - acreditado.total
    cierra = all(
        ya.get(llave, Renglon()).cantidad + cantidades.get(llave, CERO) == vendido.cantidad
        for llave, vendido in vendidos.items()
    )
    suma = _sumar(renglones.values())
    if cierra:
        _absorber(renglones, TRASLADO, documento.traslados - acreditado.traslados - suma.traslados)
        _absorber(renglones, RETENCION, documento.retenciones - acreditado.retenciones - suma.retenciones)
        totales = replace(
            _sumar(renglones.values()), traslados=max(documento.traslados - acreditado.traslados, CERO),
            retenciones=max(documento.retenciones - acreditado.retenciones, CERO), total=queda,
        )  # fmt: skip
        return NotaCalculada(renglones, totales)
    return NotaCalculada(renglones, replace(suma, total=min(suma.total, max(queda, CERO))))
