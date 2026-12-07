"""El descuento de documento de una venta repartido por partida, puro y con casos dorados (T2-03).

El CFDI lleva el descuento por concepto, así que un descuento de todo el documento se reparte entre las partidas.
Primero se vuelve un monto: el porcentaje sobre la suma de las bases, redondeado una sola vez, para que «10 %» sea el 10 %
de lo que ve el cliente y no la suma de diez redondeos. La base de una partida es su importe menos su propio descuento.

Reparto: cada partida recibe el piso de su proporción (`monto × base / suma de bases`, truncado al centavo) y los centavos
que faltan van de uno en uno a las partidas de mayor base; entre bases iguales, primero la última. La suma cuadra al
centavo y ninguna partida queda con más descuento que su base: los centavos sueltos son menos que las partidas con base,
y el piso más un centavo no alcanza a una base que no se descuenta completa.
"""

from decimal import ROUND_DOWN, Decimal

from django.core.exceptions import ValidationError

from djangom.impuestos.calculo import redondear

CERO = Decimal("0")
CIEN = Decimal("100")
PORCENTAJE = "porcentaje"
MONTO = "monto"


def monto_objetivo(tipo: str, valor: Decimal, bases: list[Decimal], decimales: int = 2) -> Decimal:
    """El descuento del documento en dinero. ValidationError con la llave `descuento_documento` si pasa de las bases."""
    suma = sum(bases, CERO)
    if tipo == PORCENTAJE:
        if not CERO <= valor <= CIEN:
            raise ValidationError({"descuento_documento": "El descuento va de 0 a 100 %."})
        return redondear(suma * valor / CIEN, decimales)
    if tipo != MONTO:
        raise ValidationError({"descuento_documento_tipo": f"Tipo de descuento «{tipo}» inválido."})
    if valor < 0 or valor != redondear(valor, decimales):
        raise ValidationError(
            {"descuento_documento": f"El descuento admite hasta {decimales} decimales y no negativo."}
        )
    if valor > suma:
        raise ValidationError(
            {"descuento_documento": f"El descuento ({valor}) pasa del subtotal con descuentos ({suma})."}
        )
    return valor


def repartir(monto: Decimal, bases: list[Decimal], decimales: int = 2) -> list[Decimal]:
    """La parte de `monto` de cada base, en el mismo orden; suman `monto` exacto (ver el docstring del módulo)."""
    suma = sum(bases, CERO)
    if not monto:
        return [CERO] * len(bases)
    if monto > suma:
        raise ValidationError(
            {"descuento_documento": f"El descuento ({monto}) pasa del subtotal con descuentos ({suma})."}
        )
    centavo = Decimal(1).scaleb(-decimales)
    partes = [(monto * b / suma).quantize(centavo, rounding=ROUND_DOWN) for b in bases]
    faltan = int((monto - sum(partes, CERO)) / centavo)
    por_base = sorted((i for i, b in enumerate(bases) if b > 0), key=lambda i: (bases[i], i), reverse=True)
    for i in por_base[:faltan]:
        partes[i] += centavo
    return partes
