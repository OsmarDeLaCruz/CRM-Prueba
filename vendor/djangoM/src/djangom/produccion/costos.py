"""El dinero de producción, en funciones puras con casos dorados (tests/test_produccion_costos.py). Sin base de datos.

Requerido de un material: cantidad por unidad × (1 + merma % / 100) × cantidad de la orden.

Costo estándar: requerido × costo de referencia congelado al liberar.

Absorción de un avance, por material, porque cada uno puede ir a distinto ritmo:

    cubiertas = cantidad de la orden × consumido / requerido    las unidades que alcanza a cubrir lo consumido
    faltan    = max(cubiertas − producido antes, cantidad)
    absorbe   = (importe − absorbido) × cantidad / faltan

El avance final absorbe todo lo que quede. Repartir sobre las unidades pendientes de la orden daría mal al consumir y
producir por tandas: consumir 40 % y producir 4 de 10 cargaría a esas 4 solo el 40 % de lo que se consumió para ellas, y
las siguientes pagarían la diferencia. La merma real suma al importe y no a lo consumido: cuesta, pero no cubre unidades.

Importes a 4 decimales, no a centavos: la suma de los avances tiene que dar exactamente lo consumido. El costo unitario
también va a 4 decimales, así que lo que entra al inventario puede diferir del importe hasta medio diezmilésimo por pieza.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

CERO = Decimal("0")
CUATRO = Decimal("0.0001")


def redondear(valor: Decimal) -> Decimal:
    return valor.quantize(CUATRO, rounding=ROUND_HALF_UP)


def requerido(por_unidad: Decimal, merma: Decimal, cantidad: Decimal) -> Decimal:
    """Nunca cero: lo muy chico redondeado a cero haría que un material de la lista dejara de contar."""
    return max(redondear(por_unidad * (1 + merma / 100) * cantidad), CUATRO)


def importe(cantidad: Decimal, costo: Decimal) -> Decimal:
    return redondear(cantidad * costo)


def costo_estandar(renglones: Iterable[tuple[Decimal, Decimal]]) -> Decimal:
    """La suma de (requerido, costo unitario)."""
    return sum((importe(cantidad, costo) for cantidad, costo in renglones), CERO)


@dataclass(frozen=True)
class Bolsa:
    """Lo que un material lleva en la orden: `consumido` sin la merma real; `importe` con ella; `absorbido`, lo que ya
    entró al inventario dentro del producto."""

    clave: str
    requerido: Decimal
    consumido: Decimal
    importe: Decimal
    absorbido: Decimal = CERO

    @property
    def pendiente(self) -> Decimal:
        return self.importe - self.absorbido


def absorber(bolsas: Iterable[Bolsa], cantidad_orden: Decimal, producido: Decimal, cantidad: Decimal,
             final: bool) -> dict[str, Decimal]:  # fmt: skip
    """{clave de la bolsa: importe que este avance absorbe}. Ver el docstring del módulo."""
    desglose = {}
    for bolsa in bolsas:
        if final:
            desglose[bolsa.clave] = bolsa.pendiente
            continue
        cubiertas = cantidad_orden * bolsa.consumido / bolsa.requerido
        faltan = max(cubiertas - producido, cantidad)
        desglose[bolsa.clave] = min(redondear(bolsa.pendiente * cantidad / faltan), bolsa.pendiente)
    return desglose


def costo_unitario(total: Decimal, cantidad: Decimal) -> Decimal:
    return redondear(total / cantidad)


@dataclass(frozen=True)
class Variacion:
    """`estandar` es el de lo producido, no el de lo planeado: una orden terminada en corto no sale favorable solo por
    haber producido menos. `fraccion` es None sin estándar contra qué medir (0.25 es 25 % arriba)."""

    estandar: Decimal
    real: Decimal
    diferencia: Decimal
    fraccion: Decimal | None


def variacion(estandar_total: Decimal, cantidad_orden: Decimal, producido: Decimal, real: Decimal) -> Variacion:
    estandar = redondear(estandar_total * producido / cantidad_orden)
    diferencia = real - estandar
    return Variacion(estandar, real, diferencia, redondear(diferencia / estandar) if estandar > 0 else None)
