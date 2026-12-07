"""El cálculo de una comisión y la elección de su regla. Sin escrituras; casos dorados en tests/test_comisiones.py."""

from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from django.db.models import Q

from .models import CENTAVO, CERO, Modo, ReglaComision


def centavos(valor: Decimal) -> Decimal:
    return Decimal(valor).quantize(CENTAVO, rounding=ROUND_HALF_UP)


def monto_de(
    base: Decimal,
    modo: str,
    porcentaje: Decimal | None = None,
    monto: Decimal | None = None,
    *,
    fijo_revertido: Decimal = CERO,
) -> Decimal:
    """La comisión de una base. Por ciento: base × porcentaje / 100, al centavo y mitades hacia afuera, así una base
    negativa (una devolución) da justo lo contrario de la positiva. Fijo: el monto por cada base positiva; una base
    en cero o negativa no paga el fijo, y solo la devolución que deja la venta devuelta por completo descuenta
    `fijo_revertido`: la suma de lo que pagó de fijo cada base que deja sin efecto, con la regla de su fecha
    (`Reglas.fijo_revertido`). Una devolución parcial no lo toca. `monto` solo se lee con base positiva, y la
    restricción `dm_regla_comision_modo` lo exige en toda regla de monto.

    shortcut: la devolución se rige por su propia regla; si es de porcentaje, no descuenta los fijos de los cobros que
    deja sin efecto, ni una de monto descuenta el porcentaje que pagaron. Mejorarlo si un CRM cambia de modo a media venta."""
    if modo == Modo.PORCENTAJE:
        return centavos(base * porcentaje / 100)
    if base > 0:
        return centavos(monto)
    # `<= 0`: la devolución que deja la venta en cero puede traer base de centavos que redondea a 0.00.
    if base <= 0 and fijo_revertido:
        return centavos(-fijo_revertido)
    return CERO.quantize(CENTAVO)


class Reglas:
    """Las reglas de una organización en memoria, para elegir la de cada base sin una consulta por fila."""

    def __init__(self, organizacion):
        self.filas = list(ReglaComision.objects.filter(Q(organizacion=organizacion) | Q(organizacion__isnull=True)))

    def para(self, comisionista_id: int, fuente: str, categoria: str, fecha: date) -> ReglaComision | None:
        """La vigente a `fecha` más específica: gana la de la persona sobre la general, luego la de la categoría, luego
        la de la fuente y luego la de la organización. Sin solapes por alcance, no hay empates."""
        candidatas = [
            r
            for r in self.filas
            if r.vigente_en(fecha)
            and r.comisionista_id in (None, comisionista_id)
            and r.fuente in ("", fuente)
            and r.categoria in ("", categoria)
        ]
        return max(
            candidatas,
            key=lambda r: (r.comisionista_id is not None, bool(r.categoria), bool(r.fuente), r.organizacion_id is not None),
            default=None,
        )

    def fijo_revertido(self, comisionista_id: int, fuente: str, categoria: str, fechas) -> Decimal:
        """Lo que pagó de fijo cada base de `fechas`, con la regla vigente en la fecha de cada una: una que se rigió por
        porcentaje, o sin regla, no suma."""
        reglas = (self.para(comisionista_id, fuente, categoria, fecha) for fecha in fechas)
        return sum((r.monto for r in reglas if r is not None and r.modo == Modo.MONTO), CERO)
