"""El QR de la URL de verificación, con segno (extra opcional «firmas»). Sin segno devuelve None y avisa en el log:
el PDF sale con la firma y la URL escrita, sin QR."""

import io
import logging

from django.utils.safestring import SafeString, mark_safe

log = logging.getLogger("djangom.firmas")


def svg_qr(texto: str, *, escala_mm: float = 0.6) -> SafeString | None:
    try:
        import segno
    except ImportError:
        log.warning('djangom.firmas: falta segno, el PDF sale sin QR; instala el extra «firmas» ("djangom[firmas]").')
        return None
    salida = io.BytesIO()
    segno.make(texto, error="m").save(
        salida, kind="svg", xmldecl=False, svgns=True, nl=False, scale=escala_mm, unit="mm", border=2
    )
    return mark_safe(salida.getvalue().decode())
