"""Costo promedio ponderado móvil: las dos únicas reglas que mueven el saldo de una existencia.

Las usan `servicios` (al registrar cada movimiento) y `servicios.recalcular_existencias` (al reconstruir el saldo desde
el libro). La misma aritmética en los dos lados es lo que permite comprobar que el saldo materializado no miente.

Entrar q piezas a costo c a una existencia con cantidad n y promedio p:

    n' = n + q
    p' = (n·p + q·c) / n'          si n > 0
    p' = c                          si n <= 0: no había existencia (o era negativa) y lo que entra fija el costo

Salir q piezas a costo c:

    n' = n − q
    p' = p                          si c = p: una salida normal sale al promedio y no lo mueve
    p' = max(n·p − q·c, 0) / n'     si c ≠ p y n' > 0: un reverso devuelve al costo del movimiento original
    p' = p                          si n' <= 0: no queda nada que promediar; la siguiente entrada lo fija

p' se redondea a 4 decimales (mitad hacia arriba) en cada paso, y así queda guardado.

Qué costo lleva cada movimiento (lo decide `servicios` y queda en `Movimiento.costo_unitario`):
- entrada: el que se captura (el de la compra).
- salida, traspaso y ajuste que resta: el promedio del almacén de donde sale. Si ese almacén no tiene existencia
  ni promedio (nunca tuvo costo), el costo de referencia del catálogo, o cero. Con existencias negativas permitidas, una salida
  sin existencia sale a ese mismo costo y deja la cantidad negativa sin mover el promedio; la siguiente entrada fija el
  promedio en su costo (n <= 0).
- ajuste que suma: el costo que se capture o, si no, el promedio (o la referencia del catálogo, o cero).
- reverso: el del movimiento original. Revertir una entrada vieja saca sus piezas a lo que costaron entonces, no al
  promedio de hoy: lo que queda se revalúa (p. ej. 15 piezas a $15 menos 10 a $10 dejan 5 a $25). Si lo que queda
  valdría menos de cero (salidas intermedias ya se llevaron el costo), el promedio queda en cero.
"""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

CERO = Decimal("0")
CUATRO = Decimal("0.0001")


def redondear(valor: Decimal) -> Decimal:
    return valor.quantize(CUATRO, rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class Saldo:
    cantidad: Decimal = CERO
    promedio: Decimal = CERO

    @property
    def valor(self) -> Decimal:
        return self.cantidad * self.promedio


def entrar(saldo: Saldo, cantidad: Decimal, costo: Decimal) -> Saldo:
    nueva = saldo.cantidad + cantidad
    if saldo.cantidad <= 0:
        return Saldo(nueva, redondear(costo))
    return Saldo(nueva, redondear((saldo.valor + cantidad * costo) / nueva))


def salir(saldo: Saldo, cantidad: Decimal, costo: Decimal) -> Saldo:
    nueva = saldo.cantidad - cantidad
    if costo == saldo.promedio or nueva <= 0:
        return Saldo(nueva, saldo.promedio)
    return Saldo(nueva, redondear(max(saldo.valor - cantidad * costo, CERO) / nueva))
