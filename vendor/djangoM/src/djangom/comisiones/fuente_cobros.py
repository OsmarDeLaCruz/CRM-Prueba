"""Fuente de referencia: cada fila de cobro sobre una venta comisiona para el vendedor de esa venta.

Una fila y no un recibo, porque un recibo reparte entre ventas de distintos vendedores. Entra lo aplicado de un anticipo
(fila positiva en la venta) y no el anticipo suelto: aún no es de ninguna venta. La devolución sobre una venta resta. El
reverso de una fila es lo que la revierte, y un reverso no comisiona.

Con varias organizaciones, el cobro de una venta sin organización nace sin ella y no comisiona en ninguna hasta que
`organizacion.asignar_huerfanos` le dé una: sin eso no hay a quién atribuirlo. El cálculo lo avisa en `sin_organizacion`.

Sale de cobros: una nota de crédito sin reembolso no mueve dinero y no baja la comisión. Una regla de monto fijo se
revierte solo con la devolución que deja en cero lo cobrado neto de la venta, en su moneda: la fuente da las fechas de los
cobros desde la última vez que quedó en cero que pudieron pagar un fijo (de la misma organización y con base positiva, como
en `bases`), y el cálculo descuenta el fijo de la regla que rigió cada uno en su fecha. Una devolución parcial ni paga ni
descuenta el fijo (`calculo.monto_de`).
"""

from datetime import date
from decimal import Decimal

from djangom.pagos.models import Direccion, Pago, Tipo

from .calculo import centavos
from .fuentes import Base, registrar_fuente
from .models import CERO

NOMBRE = "cobros"
PREFIJO = "pago:"


def base_sin_impuestos(pago: Pago) -> Decimal:
    """Lo cobrado en moneda base y sin impuestos, en la proporción de la venta: comisiona lo vendido, no el IVA."""
    venta = pago.venta
    en_moneda_base = pago.monto * pago.tipo_cambio
    if not venta.total:
        return centavos(en_moneda_base)
    return centavos(en_moneda_base * (venta.subtotal - venta.descuento) / venta.total)


def _vivas():
    return Pago.objects.filter(direccion=Direccion.COBRO, venta__isnull=False, reverso__isnull=True).exclude(
        tipo=Tipo.REVERSO
    )


def fechas_revertidas(venta_ids, organizacion) -> dict[int, tuple[date, ...]]:
    """{pk de la devolución: fechas de los cobros que deja sin efecto} de las devoluciones que dejan en cero lo cobrado neto
    de su venta. Se recorre toda la historia de la venta, no solo el mes: lo que la deja en cero depende de lo cobrado antes.
    El neto va con monto y no con base, para que un tipo de cambio distinto en la devolución no impida reconocer la total;
    los cobros que cuentan son solo los que `bases` comisionaría: de `organizacion` y con base positiva."""
    propia = getattr(organizacion, "pk", organizacion)
    filas = _vivas().filter(venta_id__in=venta_ids).select_related("venta").order_by("venta_id", "fecha", "pk")
    revierten, venta, neto, cobros = {}, None, CERO, []
    for pago in filas.iterator(chunk_size=1000):
        if pago.venta_id != venta:
            venta, neto, cobros = pago.venta_id, CERO, []
        antes, neto = neto, neto + pago.monto
        if pago.monto > 0:
            if pago.organizacion_id == propia and base_sin_impuestos(pago) > 0:
                cobros.append(pago.fecha)
        elif pago.monto < 0 and antes > 0 >= neto:
            if cobros:
                revierten[pago.pk] = tuple(cobros)
            cobros = []
    return revierten


def bases(desde, hasta, organizacion):
    filas = _vivas().filter(fecha__range=(desde, hasta), organizacion=organizacion).select_related("venta")
    devueltas = filas.filter(monto__lt=0).order_by().values_list("venta_id", flat=True).distinct()
    revierten = fechas_revertidas(list(devueltas), organizacion)
    for pago in filas.iterator(chunk_size=1000):
        yield Base(
            clave=f"{PREFIJO}{pago.pk}", fecha=pago.fecha, monto=base_sin_impuestos(pago),
            comisionista_id=pago.venta.vendedor_id, referencia=f"{pago.folio} · {pago.venta.folio}",
            fechas_revertidas=revierten.get(pago.pk, ()),
        )  # fmt: skip


def revertidas(claves: list[str]) -> dict:
    ids = [int(c.removeprefix(PREFIJO)) for c in claves if c.startswith(PREFIJO)]
    reversos = Pago.objects.filter(revierte_id__in=ids).values_list("revierte_id", "fecha")
    return {f"{PREFIJO}{pk}": fecha for pk, fecha in reversos}


def registrar() -> None:
    registrar_fuente(NOMBRE, "Cobros de ventas", bases, revertidas)
