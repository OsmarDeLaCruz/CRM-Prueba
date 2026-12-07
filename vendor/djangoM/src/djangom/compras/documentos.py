"""La orden de compra para el proveedor: su PDF y su envío por correo.

Mismo molde que djangom.ventas.documentos; lo común viene de djangom.documentos: los datos de la empresa
(DOCUMENTOS_EMISOR, que en una orden de compra es quien compra), el desglose de impuestos, la hoja de estilos del PDF
y el envío por correo. El PDF sale de `djangom/compras/pdf.html` con djangom.exportar.html_a_pdf
(WeasyPrint, extra `pdf`; sin él lanza `DependenciaFaltante`).
"""

from django.db import transaction
from django.template.loader import render_to_string
from django.utils import timezone

from djangom.conf import ajuste
from djangom.documentos import correo
from djangom.documentos.letras import importe_con_letra
from djangom.documentos.pdf import css, desglose, emisor
from djangom.exportar import html_a_pdf

from . import inventario, servicios
from .models import Estado, OrdenCompra


def datos_del_proveedor(orden) -> dict:
    """Los datos del proveedor que van en el documento: los congelados al enviarla, o los de hoy en un borrador."""
    return orden.datos_proveedor or servicios.datos_de_proveedor(orden.proveedor)


def contexto(orden) -> dict:
    partidas = list(orden.partidas.all())
    return {
        "orden": orden,
        "partidas": partidas,
        "desglose": desglose(servicios.calculo(partidas, orden.moneda)),
        "con_letra": importe_con_letra(orden.total, orden.moneda),
        "proveedor": datos_del_proveedor(orden),
        "emisor": emisor(documento=orden),
        "almacen": inventario.nombre_almacen(orden.almacen_id),
        "cancelada": orden.estado == Estado.CANCELADA,
        "con_descuento": any(p.descuento_porcentaje for p in partidas),
        "css": css(),
        "generado": timezone.localtime(),
    }


def html_de(orden) -> str:
    """El HTML del PDF (se prueba y se ve en el navegador sin WeasyPrint)."""
    return render_to_string("djangom/compras/pdf.html", contexto(orden))


def pdf_de(orden) -> bytes:
    return html_a_pdf(html_de(orden))


def nombre_pdf(orden) -> str:
    return f"{orden.titulo}.pdf"


def mensaje_por_defecto(orden) -> str:
    return render_to_string(
        "djangom/compras/correo/mensaje.txt",
        {"orden": orden, "emisor": emisor(documento=orden), "proveedor": datos_del_proveedor(orden)},
    ).strip()


AVISO_CAMBIO = (
    "La orden cambió mientras se mandaba el correo y salió la versión anterior: revísala y vuelve a enviarla."
)


def enviar_por_correo(orden, usuario, para, asunto: str, mensaje: str, *, copia="") -> list[str]:
    """Manda el PDF adjunto y lo anota en la bitácora (documentos.correo); un borrador pasa a enviada. Si el correo
    falla, no queda como enviada ni se anota. Devuelve a quiénes se mandó.

    Banco de carga 2026-10-31: el PDF (WeasyPrint, segundos de CPU) y el SMTP corrían con la fila bloqueada. Ahora el
    PDF sale antes de la transacción y el candado se toma después de mandar el correo, solo para la transición; si
    la orden cambió entre el PDF y el candado, no se congela como enviada: se queda en borrador, la nota del
    correo, que ya salió, se queda, y la función regresa sin lanzar (consejo 2026-10-31: lanzar dentro de la
    transacción del ejecutor revertía la nota igual). Quien llama distingue ese caso porque sigue en borrador; el
    texto para pedir volver a enviarla es AVISO_CAMBIO."""
    destinatarios, con_copia = correo.destinatarios(para, copia)
    if orden.estado == Estado.BORRADOR:  # el PDF de un borrador, con lo que hay hoy en la base (lo que congela enviar)
        orden = OrdenCompra.objects.select_related("proveedor").get(pk=orden.pk)
        # Consejo 2026-10-31: un borrador reabierto conserva los datos congelados del envío anterior y el PDF sale
        # antes de que enviar los rehaga; se congelan aquí, en memoria (esta copia no se guarda), los de hoy.
        orden.datos_proveedor = servicios.datos_de_proveedor(orden.proveedor)
    if orden.estado == Estado.CANCELADA:
        raise servicios.TransicionInvalida("Está cancelada: no se envía.")
    if not orden.partidas.exists():
        raise servicios.TransicionInvalida("Agrega al menos una partida antes de enviarla.")
    borrador = orden.estado == Estado.BORRADOR
    archivo = pdf_de(orden)
    # Releída justo antes del SMTP: si la cancelaron o la cambiaron mientras salía el PDF, no se manda (consejo
    # 2026-10-31). Lo que cambie durante el SMTP mismo lo atrapa el candado de abajo.
    estado, actualizado = OrdenCompra.objects.filter(pk=orden.pk).values_list("estado", "actualizado").get()
    if estado == Estado.CANCELADA:
        raise servicios.TransicionInvalida("Está cancelada: no se envía.")
    if borrador and actualizado != orden.actualizado:
        raise servicios.TransicionInvalida(
            "La orden cambió mientras se preparaba el PDF: revísala y vuelve a enviarla."
        )
    with transaction.atomic(using=servicios._db()):
        enviados = correo.enviar_pdf(
            orden, usuario, destinatarios, con_copia, asunto, mensaje, archivo=archivo, nombre=nombre_pdf(orden),
            remitente=ajuste("COMPRAS_CORREO_REMITENTE", None),
        )  # fmt: skip
        if borrador:
            bloqueada = servicios._bloquear(orden)
            if bloqueada.actualizado == orden.actualizado:
                servicios.enviar(bloqueada, usuario, nota="Se envió por correo.")
    # Si cambió no se congela como enviada una versión que el destinatario no recibió, pero tampoco se
    # lanza: el correo ya salió y su nota en la bitácora debe quedarse aunque esto corra dentro de otra transacción.
    return enviados
