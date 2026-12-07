"""Los dos cálculos de dinero del mostrador, puros y con casos dorados: repartir lo recibido y el corte de un turno."""

from dataclasses import dataclass
from decimal import Decimal

from django.core.exceptions import ValidationError

from djangom.conf import ajuste
from djangom.sat import FormaPago

CERO = Decimal("0")
ENTRADA = "entrada"
RETIRO = "retiro"
FORMAS = [FormaPago.C01.value, FormaPago.C04.value, FormaPago.C28.value, FormaPago.C03.value]


def forma_efectivo() -> str:
    return ajuste("POS_FORMA_EFECTIVO", FormaPago.C01.value)


def formas() -> list[str]:
    """Las formas de pago que acepta la caja, en el orden de la pantalla."""
    return list(ajuste("POS_FORMAS", FORMAS))


@dataclass(frozen=True)
class Recibido:
    """Lo que entrega el cliente en una forma de pago. `referencia`: la del voucher o la transferencia."""

    forma: str
    monto: Decimal
    referencia: str = ""


@dataclass(frozen=True)
class Cobro:
    forma: str
    monto: Decimal
    referencia: str = ""


@dataclass(frozen=True)
class Reparto:
    cobros: tuple[Cobro, ...]
    cambio: Decimal

    @property
    def principal(self) -> str:
        """La forma de mayor monto: la que pide el comprobante (la primera si empatan)."""
        return max(self.cobros, key=lambda c: c.monto).forma if self.cobros else ""


def repartir_cobro(total: Decimal, recibidos: list[Recibido], efectivo: str | None = None) -> Reparto:
    """Qué se cobra en cada forma para cubrir `total` y cuánto cambio se da. Solo el efectivo da cambio: lo demás se cobra
    tal cual y lo que recibe el efectivo es lo que falte. Varios efectivos se juntan en uno. ValidationError si no alcanza
    o si otra forma se pasa del total."""
    efectivo = efectivo or forma_efectivo()
    ajenos = [r for r in recibidos if r.forma != efectivo]
    en_efectivo = sum((r.monto for r in recibidos if r.forma == efectivo), CERO)
    sin_efectivo = sum((r.monto for r in ajenos), CERO)
    if sin_efectivo > total:
        raise ValidationError(
            {"cobros": f"Sin efectivo se reciben ${sin_efectivo:,.2f} y la venta es de ${total:,.2f}: "
             "solo el efectivo da cambio."}
        )  # fmt: skip
    falta = total - sin_efectivo
    if en_efectivo < falta:
        raise ValidationError({"cobros": f"Faltan ${falta - en_efectivo:,.2f} para cubrir ${total:,.2f}."})
    cobros = [Cobro(r.forma, r.monto, r.referencia) for r in ajenos]
    if falta > 0:
        cobros.insert(0, Cobro(efectivo, falta))
    return Reparto(tuple(cobros), en_efectivo - falta)


def monto_a_reembolsar(total_nota: Decimal, saldo: Decimal) -> Decimal:
    """Cuánto dinero sale por una nota, dado el saldo de la venta ya con la nota: lo pagado de más, sin pasar de la nota.
    Si `pagos` ya revirtió cobros, el saldo lo dice y ese dinero no sale otra vez."""
    return min(total_nota, max(-saldo, CERO))


def repartir_reembolso(monto: Decimal, cobrado: dict[str, Decimal], forma: str = "") -> tuple[tuple[str, Decimal], ...]:
    """En qué forma sale el reembolso: toda en `forma` si se pide; si no, en la forma en que entró, primero la de mayor monto
    cobrado (la primera por clave si empatan). ValidationError si lo cobrado por esas formas no alcanza: el resto se cobró
    fuera de la caja y alguien tiene que elegir en qué forma regresa."""
    if monto <= 0:
        return ()
    if forma:
        return ((forma, monto),)
    salen, falta = [], monto
    for clave, neto in sorted(cobrado.items(), key=lambda par: (-par[1], par[0])):
        parte = min(falta, neto)
        if parte > 0:
            salen.append((clave, parte))
            falta -= parte
    if falta > 0:
        raise ValidationError({"forma_pago": f"Hay ${falta:,.2f} cobrados fuera de la caja: elige en qué forma salen."})
    return tuple(salen)


@dataclass(frozen=True)
class LineaCorte:
    """Una forma de pago del corte. `cobros` y `devoluciones` en positivo; `contado` y `diferencia`, None sin arqueo."""

    forma: str
    fondo: Decimal
    cobros: Decimal
    devoluciones: Decimal
    entradas: Decimal
    retiros: Decimal
    esperado: Decimal
    contado: Decimal | None
    diferencia: Decimal | None


@dataclass(frozen=True)
class Corte:
    lineas: tuple[LineaCorte, ...]

    @property
    def esperado(self) -> Decimal:
        return sum((linea.esperado for linea in self.lineas), CERO)

    @property
    def contado(self) -> Decimal | None:
        contados = [linea.contado for linea in self.lineas if linea.contado is not None]
        return sum(contados, CERO) if contados else None

    @property
    def diferencia(self) -> Decimal | None:
        return None if self.contado is None else self.contado - self.esperado

    def linea(self, forma: str) -> LineaCorte | None:
        return next((linea for linea in self.lineas if linea.forma == forma), None)


def calcular_corte(fondo: Decimal, cobros, movimientos, contado: dict | None = None,
                   efectivo: str | None = None) -> Corte:  # fmt: skip
    """El corte: `cobros` son [(forma, monto con signo)] de `Pago`; `movimientos`, [(tipo, monto)] de `MovimientoCaja`.

    Efectivo esperado = fondo + cobros − devoluciones + entradas − retiros; otra forma = cobros − devoluciones. Una forma
    sale si tiene algo esperado o contado, y el efectivo siempre. `contado` ({forma: monto}) da la diferencia: contado −
    esperado, positiva si sobra. El cambio no aparece porque nunca fue un cobro."""
    efectivo = efectivo or forma_efectivo()
    entra: dict[str, Decimal] = {}
    sale: dict[str, Decimal] = {}
    for forma, monto in cobros:
        destino = entra if monto > 0 else sale
        destino[forma] = destino.get(forma, CERO) + abs(monto)
    entradas = sum((m for tipo, m in movimientos if tipo == ENTRADA), CERO)
    retiros = sum((m for tipo, m in movimientos if tipo == RETIRO), CERO)
    contado = contado or {}
    claves = sorted({efectivo, *entra, *sale, *contado}, key=lambda f: (f != efectivo, f))
    lineas = []
    for forma in claves:
        propio = (fondo, entradas, retiros) if forma == efectivo else (CERO, CERO, CERO)
        esperado = propio[0] + entra.get(forma, CERO) - sale.get(forma, CERO) + propio[1] - propio[2]
        lineas.append(LineaCorte(
            forma=forma, fondo=propio[0], cobros=entra.get(forma, CERO), devoluciones=sale.get(forma, CERO),
            entradas=propio[1], retiros=propio[2], esperado=esperado, contado=contado.get(forma),
            diferencia=contado[forma] - esperado if forma in contado else None,
        ))  # fmt: skip
    return Corte(tuple(lineas))
