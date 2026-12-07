"""El ticket de una venta de mostrador: HTML imprimible y PDF, con las piezas de djangom.documentos.

`contexto` es la parte que un CRM reutiliza con su propia plantilla. Mandarlo a una impresora física no es de este módulo.
"""

from django.template.loader import render_to_string
from django.utils import timezone

from djangom.documentos.letras import importe_con_letra
from djangom.documentos.pdf import css, desglose, emisor
from djangom.exportar import html_a_pdf
from djangom.pagos.models import Pago, Tipo
from djangom.ventas import servicios as ventas
from djangom.ventas.documentos import datos_del_cliente

from .consultas import nombre_forma
from .corte import forma_efectivo
from .models import EstadoMostrador, VentaMostrador


def contexto(mostrador: VentaMostrador) -> dict:
    """Todo lo que pinta el ticket. Lo cobrado sale de `Pago`; lo entregado en efectivo es lo cobrado más el cambio."""
    venta = mostrador.venta
    partidas = list(venta.partidas.all())
    filas = Pago.objects.filter(grupo__in=mostrador.recibos.values("grupo"), tipo__in=Tipo.positivos()).order_by("pk")
    cobros = [
        {"forma": f.forma_pago, "forma_texto": nombre_forma(f.forma_pago), "monto": f.monto,
         "referencia": f.referencia, "folio": f.folio}
        for f in filas
    ]  # fmt: skip
    return {
        "mostrador": mostrador,
        "venta": venta,
        "partidas": partidas,
        "desglose": desglose(ventas.calculo(partidas, venta.moneda, venta=venta)),
        "con_letra": importe_con_letra(venta.total, venta.moneda),
        "cliente": datos_del_cliente(venta),
        "emisor": emisor(documento=venta),
        "cobros": cobros,
        "efectivo": forma_efectivo(),
        "cambio": mostrador.cambio,
        "anulada": mostrador.estado != EstadoMostrador.VIGENTE,
        "css": css(),
        "generado": timezone.localtime(),
    }


def html_de(mostrador: VentaMostrador) -> str:
    return render_to_string("djangom/pos/ticket.html", contexto(mostrador))


def pdf_de(mostrador: VentaMostrador) -> bytes:
    return html_a_pdf(html_de(mostrador))


def nombre_pdf(mostrador: VentaMostrador) -> str:
    return f"Ticket {mostrador.venta}.pdf"
