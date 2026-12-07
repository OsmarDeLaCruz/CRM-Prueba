"""El documento de la venta para el cliente: PDF de la cotización o del pedido y su envío por correo.

El PDF sale de `djangom/ventas/pdf.html` (HTML neutro, colores en tokens --dm-*, CSS en línea) con
djangom.exportar.html_a_pdf (WeasyPrint, extra `pdf`; sin él lanza `DependenciaFaltante`). Los datos del emisor
vienen de djangom.documentos.pdf.emisor (DJANGOM["DOCUMENTOS_EMISOR"], o VENTAS_EMISOR por compatibilidad). Montos e impuestos
agrupados salen de `servicios.calculo` (djangom.impuestos); el importe con letra, de djangom.documentos.letras.
"""

from django.db import transaction
from django.template.loader import render_to_string
from django.utils import timezone

from djangom.conf import ajuste
from djangom.documentos import correo
from djangom.documentos.letras import importe_con_letra
from djangom.documentos.pdf import css, desglose, emisor
from djangom.exportar import html_a_pdf

from . import servicios
from .models import Estado, Venta


def datos_del_cliente(venta) -> dict:
    """Los datos del cliente que van en el documento: los congelados al enviar o aceptar, o los de hoy en un
    borrador."""
    if venta.datos_cliente:
        return venta.datos_cliente
    c = venta.cliente
    return {"nombre": c.nombre, "razon_social": c.razon_social, "rfc": c.rfc, "regimen_fiscal": c.regimen_fiscal,
            "cp_fiscal": c.cp_fiscal, "correo": c.correo}  # fmt: skip


def entrega_de(venta) -> str:
    """Dónde se entrega: el texto congelado al enviar o aceptar, o la dirección de hoy en un borrador."""
    return venta.entrega_en or (venta.direccion_entrega.texto if venta.direccion_entrega_id else "")


def contexto(venta) -> dict:
    partidas = list(venta.partidas.all())
    documento = servicios.calculo(partidas, venta.moneda, venta=venta)
    return {
        "venta": venta,
        "partidas": partidas,
        "desglose": desglose(documento),
        "con_letra": importe_con_letra(venta.total, venta.moneda),
        "cliente": datos_del_cliente(venta),
        "entrega": entrega_de(venta),
        "emisor": emisor(documento=venta),
        "es_pedido": bool(venta.folio_pedido),
        "cancelada": venta.estado == Estado.CANCELADA,
        "con_descuento": any(p.descuento_porcentaje for p in partidas),
        "css": css(),
        "generado": timezone.localtime(),
    }


def html_de(venta) -> str:
    """El HTML del PDF (se prueba y se ve en el navegador sin WeasyPrint)."""
    return render_to_string("djangom/ventas/pdf.html", contexto(venta))


def pdf_de(venta) -> bytes:
    return html_a_pdf(html_de(venta))


def nombre_pdf(venta) -> str:
    return f"{venta.titulo}.pdf"


AVISO_CAMBIO = (
    "La cotización cambió mientras se mandaba el correo y salió la versión anterior: revísala y vuelve a enviarla."
)


def enviar_por_correo(venta, usuario, para, asunto: str, mensaje: str, *, copia="") -> list[str]:
    """Manda el PDF adjunto y lo anota en la bitácora (documentos.correo); un borrador pasa a enviada. Si el correo
    falla, no queda como enviada ni se anota. Devuelve a quiénes se mandó.

    Banco de carga 2026-10-31: el PDF (WeasyPrint, segundos de CPU) y el SMTP corrían con la fila bloqueada. Ahora el
    PDF sale antes de la transacción y el candado se toma después de mandar el correo, solo para la transición; si
    la cotización cambió entre el PDF y el candado, no se congela como enviada: se queda en borrador, la nota del
    correo, que ya salió, se queda, y la función regresa sin lanzar (consejo 2026-10-31: lanzar dentro de la
    transacción del ejecutor revertía la nota igual). Quien llama distingue ese caso porque sigue en borrador; el
    texto para pedir volver a enviarla es AVISO_CAMBIO."""
    destinatarios, con_copia = correo.destinatarios(para, copia)
    if venta.estado == Estado.BORRADOR:  # el PDF de un borrador, con lo que hay hoy en la base (lo que congela enviar)
        venta = Venta.objects.select_related("cliente", "direccion_entrega").get(pk=venta.pk)
        # Consejo 2026-10-31: un borrador reabierto conserva los datos congelados del envío anterior y el PDF sale
        # antes de que enviar los rehaga; se congelan aquí, en memoria (esta copia no se guarda), los de hoy.
        servicios._congelar_cliente(venta)
    if venta.estado == Estado.CANCELADA:
        raise servicios.TransicionInvalida("Está cancelada: no se envía.")
    if not venta.partidas.exists():
        raise servicios.TransicionInvalida("Agrega al menos una partida antes de enviarla.")
    borrador = venta.estado == Estado.BORRADOR
    archivo = pdf_de(venta)
    # Releída justo antes del SMTP: si la cancelaron o la cambiaron mientras salía el PDF, no se manda (consejo
    # 2026-10-31). Lo que cambie durante el SMTP mismo lo atrapa el candado de abajo.
    estado, actualizado = Venta.objects.filter(pk=venta.pk).values_list("estado", "actualizado").get()
    if estado == Estado.CANCELADA:
        raise servicios.TransicionInvalida("Está cancelada: no se envía.")
    if borrador and actualizado != venta.actualizado:
        raise servicios.TransicionInvalida(
            "La cotización cambió mientras se preparaba el PDF: revísala y vuelve a enviarla."
        )
    with transaction.atomic(using=servicios._db()):
        enviados = correo.enviar_pdf(
            venta, usuario, destinatarios, con_copia, asunto, mensaje, archivo=archivo, nombre=nombre_pdf(venta),
            remitente=ajuste("VENTAS_CORREO_REMITENTE", None),
        )  # fmt: skip
        if borrador:
            bloqueada = servicios._bloquear(venta)
            if bloqueada.actualizado == venta.actualizado:
                servicios.enviar(bloqueada, usuario, nota="Se envió por correo.")
    # Si cambió no se congela como enviada una versión que el destinatario no recibió, pero tampoco se
    # lanza: el correo ya salió y su nota en la bitácora debe quedarse aunque esto corra dentro de otra transacción.
    return enviados


def asunto_por_defecto(venta) -> str:
    emisor_nombre = ajuste("VENTAS_EMISOR", {}).get("nombre", "")
    return f"{venta.titulo}{f' · {emisor_nombre}' if emisor_nombre else ''}"


def mensaje_por_defecto(venta) -> str:
    return render_to_string(
        "djangom/ventas/correo/mensaje.txt",
        {"venta": venta, "emisor": emisor(documento=venta), "cliente": datos_del_cliente(venta)},
    ).strip()
