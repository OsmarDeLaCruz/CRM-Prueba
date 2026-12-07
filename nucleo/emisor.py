"""Emisor del PDF armado desde una RazonSocial, con las llaves de `djangom.documentos.pdf.CAMPOS_EMISOR`.

`emisor_de_documento` es DJANGOM["DOCUMENTOS_EMISOR_DE"]: djangom.documentos la llama con el documento (una venta, una
orden de compra, un pago) y cada PDF sale con su razón social. Los documentos de djangoM la llevan en su extensión
COEBSA (`venta.coebsa`, `orden.coebsa`); los propios, en `razon_social`.
"""

import base64
import mimetypes

from djangom.documentos.pdf import CAMPOS_EMISOR

from .models import RazonSocial
from .templatetags.nucleo_formato import telefono_legible


def _logo_data(razon: RazonSocial) -> str:
    """El logo como `data:` (el PDF no pide nada a la red ni al disco por URL). Vacío si no hay o no se puede leer."""
    if not razon.logo:
        return ""
    try:
        with razon.logo.open("rb") as archivo:
            contenido = archivo.read()
    except OSError:
        return ""
    tipo = mimetypes.guess_type(razon.logo.name)[0] or "image/png"
    return f"data:{tipo};base64,{base64.b64encode(contenido).decode('ascii')}"


def emisor_de(razon: RazonSocial | None) -> dict:
    """Los datos del encabezado del PDF para `razon`; sin razón, todas las llaves vacías."""
    datos = dict.fromkeys(CAMPOS_EMISOR, "")
    if razon is None:
        return datos
    datos.update(
        nombre=razon.nombre_corto,
        razon_social=razon.nombre,
        rfc=razon.rfc,
        regimen=razon.regimen_fiscal,
        cp="" if razon.codigo_postal and razon.codigo_postal in razon.direccion else razon.codigo_postal,
        direccion=razon.direccion,
        telefono=telefono_legible(razon.telefono),
        correo=razon.correo,
        sitio=razon.sitio,
        logo=_logo_data(razon),
        color=razon.color_primario,
    )
    return datos


def razon_de(documento) -> RazonSocial | None:
    """La razón social del documento: su FK `razon_social` o la de su extensión `coebsa`."""
    for fuente in (documento, getattr(documento, "coebsa", None)):
        razon = getattr(fuente, "razon_social", None) if fuente is not None else None
        if isinstance(razon, RazonSocial):
            return razon
    return None


def emisor_de_documento(documento) -> dict | None:
    """Para DOCUMENTOS_EMISOR_DE; None si el documento no tiene razón social (djangoM usa el emisor global)."""
    razon = razon_de(documento)
    return emisor_de(razon) if razon is not None else None
