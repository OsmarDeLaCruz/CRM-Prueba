"""Etiquetas de djangom.firmas: `{% firma_campo form.firma %}`, `{{ firma|firma_svg }}` y `{% firma_pdf firma %}`."""

from django import template
from django.template.loader import render_to_string

from .. import qr, servicios, trazo

register = template.Library()


@register.simple_tag
def firma_campo(campo):
    """El campo de firma con su etiqueta, errores, CSS y JS."""
    return render_to_string("djangom/firmas/campo.html", {"campo": campo})


@register.filter
def firma_svg(firma):
    """El SVG de una Firma, dibujado por el servidor desde su trazo."""
    return trazo.svg(firma.trazo, titulo=f"Firma de {firma.nombre}")


@register.filter
def etiqueta_rol(rol: str) -> str:
    return servicios.etiqueta_rol(rol)


@register.simple_tag(takes_context=True)
def firma_pdf(context, firma):
    """La firma para un PDF: el SVG del trazo, nombre, rol, fecha y un QR a la verificación pública. La URL es absoluta
    con FIRMAS_URL_BASE o con la petición del contexto. Sin el extra «firmas» (segno) sale sin QR y avisa en el log."""
    url = servicios.url_verificacion(firma, context.get("request"))
    return render_to_string(
        "djangom/firmas/pdf.html",
        {
            "firma": firma,
            "rol": servicios.etiqueta_rol(firma.rol),
            "svg": trazo.svg(firma.trazo, titulo=f"Firma de {firma.nombre}", llenar=True),
            "url": url,
            "qr": qr.svg_qr(url),
        },
    )
