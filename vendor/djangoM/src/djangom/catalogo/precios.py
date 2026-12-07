"""El precio de un producto según la lista, la cantidad y la fecha: una sola función, con casos dorados en las pruebas.

Regla de `precio_de(producto, lista=None, cantidad=1, fecha=None)`:

1. La lista que aplica: la pedida si está activa y vigente en `fecha` (hoy si no se da); si no, la lista por defecto
   (si está activa y vigente). Se consulta una sola: la pedida y vigente sin precio para el producto no cae a la por
   defecto.
2. De los renglones del producto en esa lista cuya cantidad mínima es menor o igual que `cantidad`, gana el de la
   cantidad mínima más alta (el escalón por volumen que se alcanzó); a igual cantidad mínima, el precio fijo gana al
   descuento. Así un fijo desde 1 no anula un descuento por volumen desde 100.
3. Un descuento se aplica sobre el precio base del producto y se redondea a 4 decimales (medio hacia arriba). Un
   descuento cuya lista no está en la moneda del producto se ignora (el modelo no deja guardarlo; esto cubre el
   producto que cambió de moneda después).
4. Si nada aplica, el precio base del producto, en su moneda.

`precio_con_origen` dice además de qué lista y renglón salió, y en qué moneda (la de la lista si el precio vino de
una, la del producto si es el base): un precio fijo de una lista en USD es un precio en USD.
"""

from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from django.utils import timezone

from .models import DECIMALES_PRECIO, ListaPrecios, PrecioEnLista, Producto

CUANTO = Decimal(1).scaleb(-DECIMALES_PRECIO)
CIEN = Decimal("100")


@dataclass(frozen=True)
class Precio:
    monto: Decimal
    moneda: str
    lista: ListaPrecios | None = None
    renglon: PrecioEnLista | None = None

    @property
    def origen(self) -> str:
        """«base», «fijo» o «descuento»."""
        if self.renglon is None:
            return "base"
        return "fijo" if self.renglon.es_fijo else "descuento"


def lista_por_defecto() -> ListaPrecios | None:
    return ListaPrecios.objects.filter(por_defecto=True).first()


def aplicar_descuento(base: Decimal, porcentaje: Decimal) -> Decimal:
    return (Decimal(base) * (CIEN - Decimal(porcentaje)) / CIEN).quantize(CUANTO, rounding=ROUND_HALF_UP)


def elegir_renglon(renglones, cantidad: Decimal, moneda_producto: str, moneda_lista: str) -> PrecioEnLista | None:
    """El renglón que manda (regla 2 y 3) entre los de un producto en una lista; None si ninguno aplica."""
    aplican = [
        r for r in renglones
        if r.cantidad_minima <= cantidad and (r.es_fijo or moneda_lista == moneda_producto)
    ]  # fmt: skip
    if not aplican:
        return None
    return max(aplican, key=lambda r: (r.cantidad_minima, r.es_fijo))


def _listas(lista: ListaPrecios | None, fecha) -> list[ListaPrecios]:
    """La lista que aplica (regla 1), como lista de cero o un elemento."""
    if lista is not None and lista.vigente(fecha):
        return [lista]
    defecto = lista_por_defecto()
    return [defecto] if defecto is not None and defecto.vigente(fecha) else []


def precio_con_origen(producto: Producto, lista: ListaPrecios | None = None, cantidad=1, fecha=None) -> Precio:
    """El precio y de dónde salió (ver la regla en el docstring del módulo)."""
    return precios_para([producto], lista, cantidad, fecha)[producto.pk]


def precio_de(producto: Producto, lista: ListaPrecios | None = None, cantidad=1, fecha=None) -> Decimal:
    """El precio unitario sin impuestos de `producto` (ver la regla en el docstring del módulo)."""
    return precio_con_origen(producto, lista, cantidad, fecha).monto


def precios_para(productos, lista: ListaPrecios | None = None, cantidad=1, fecha=None) -> dict[int, Precio]:
    """{pk: Precio} de varios productos con dos consultas por lista y no una por producto (la búsqueda JSON)."""
    productos = list(productos)
    cantidad = Decimal(str(cantidad))
    fecha = fecha or timezone.localdate()
    resultado: dict[int, Precio] = {}
    for candidata in _listas(lista, fecha):
        faltan = [p for p in productos if p.pk not in resultado]
        if not faltan:
            break
        por_producto: dict = {}
        for r in PrecioEnLista.objects.filter(lista=candidata, producto__in=faltan).order_by():
            por_producto.setdefault(r.producto_id, []).append(r)
        for p in faltan:
            renglon = elegir_renglon(por_producto.get(p.pk, []), cantidad, p.moneda, candidata.moneda)
            if renglon is not None:
                monto = renglon.precio if renglon.es_fijo else aplicar_descuento(p.precio, renglon.descuento)
                resultado[p.pk] = Precio(monto, candidata.moneda, candidata, renglon)
    for p in productos:
        resultado.setdefault(p.pk, Precio(p.precio, p.moneda))
    return resultado
