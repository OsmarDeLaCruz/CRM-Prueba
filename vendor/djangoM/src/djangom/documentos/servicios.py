"""Las piezas de escritura que comparten los documentos con partidas (ventas, compras): leer un número capturado,
copiar la configuración fiscal como texto, escribir los montos calculados, tomar un folio y acotar la fecha.

Errores: ValidationError con el texto para el usuario.
"""

from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.utils import timezone

from djangom.conf import ajuste
from djangom.folios.models import Serie
from djangom.folios.servicios import SerieDesconocida, siguiente
from djangom.formato import decimal_de  # noqa: F401 - ventas y compras lo piden desde aquí
from djangom.periodo import limites

# El total más alto que cabe en DecimalField(14, 2). Creativo H149: un subtotal en el tope dejaba de caber al sumarle
# el IVA y la base tronaba al guardar.
TOPE = Decimal("999999999999.99")
# La fecha del documento va del piso de los filtros de periodo a un mes adelante (Creativo N06: un año mal tecleado
# sacaba un folio de otro mes y dejaba el documento fuera de todo filtro).
DIAS_ADELANTE = 31
# La configuración fiscal de una partida libre (sin producto) si el proyecto no da la suya: IVA 16 %.
FISCAL_LIBRE = {"objeto_impuesto": "02", "iva": "16", "ieps_tasa": None, "retiene_iva": None, "retiene_isr": None}
CERO = Decimal("0")


def texto_fiscal(config: dict) -> dict:
    """La configuración fiscal con las tasas como texto (JSON no guarda Decimal; impuestos acepta texto)."""
    return {llave: None if valor is None else str(valor) for llave, valor in config.items()}


def aplicar_montos(documento, partidas: list, calculado) -> None:
    """Escribe en memoria los montos del DocumentoCalculado (djangom.impuestos) en el documento y en cada partida, en
    el mismo orden. Sin cálculo (sin partidas), todo en cero. ValidationError si el total no cabe en la base."""
    if calculado is None:
        documento.subtotal = documento.descuento = documento.traslados = documento.retenciones = documento.total = CERO
        return
    for partida, calculada in zip(partidas, calculado.partidas, strict=True):
        partida.importe, partida.descuento, partida.total = calculada.importe, calculada.descuento, calculada.total
        partida.traslados = sum((t.importe or CERO for t in calculada.traslados), CERO)
        partida.retenciones = sum((r.importe or CERO for r in calculada.retenciones), CERO)
    documento.subtotal, documento.descuento, documento.total = calculado.subtotal, calculado.descuento, calculado.total
    documento.traslados, documento.retenciones = calculado.total_traslados, calculado.total_retenciones
    if max(documento.subtotal, documento.total) > TOPE:
        raise ValidationError("El total pasa del máximo que se puede guardar: revisa cantidades y precios.")


def limites_fecha(hoy=None):
    """(desde, hasta) de la fecha que acepta un documento nuevo: del piso de los filtros de periodo a DIAS_ADELANTE."""
    hoy = hoy or timezone.localdate()
    return limites(hoy)[0], hoy + timedelta(days=DIAS_ADELANTE)


def folio(serie_ajuste: str, serie: str, prefijo_ajuste: str, prefijo: str, fecha, organizacion=None) -> str:
    """El siguiente folio de la serie DJANGOM[serie_ajuste] (o `serie`), en la transacción en curso. Si la serie no
    existe ni está configurada, se crea con el prefijo DJANGOM[prefijo_ajuste] (o `prefijo`) y el formato por defecto
    de djangom.folios.

    Una `organizacion` con `prefijo_folios` tiene serie propia, «cotizaciones-coe», con folios «COE-COT-00001»: el prefijo
    es único, así que dos organizaciones no comparten folio. Sin prefijo, la serie de siempre, sin importar cuántas haya."""
    clave = ajuste(serie_ajuste, serie)
    inicial = ajuste(prefijo_ajuste, prefijo)
    propio = getattr(organizacion, "prefijo_folios", "")
    if propio:
        clave, inicial = f"{clave}-{propio.lower()}", f"{propio}-{inicial}"
    try:
        return siguiente(clave, fecha=fecha)
    except SerieDesconocida:
        Serie.objects.get_or_create(clave=clave, defaults={"prefijo": inicial})
        return siguiente(clave, fecha=fecha)


def llamar_inventario(funcion, *args, **kwargs):
    """Llama una función de djangom.inventario.servicios y entrega su error (ValueError, LookupError) como
    ValidationError con su texto, para que la vista lo pinte y la transacción del documento caiga."""
    try:
        return funcion(*args, **kwargs)
    except ValidationError:
        raise
    except (ValueError, LookupError) as error:
        raise ValidationError(str(error)) from error
