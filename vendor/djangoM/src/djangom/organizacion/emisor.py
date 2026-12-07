"""Emisor del PDF desde la organización: lo que se pone en DJANGOM["DOCUMENTOS_EMISOR_DE"]."""

from .activa import para_alta


def datos_de(organizacion) -> dict:
    """Las llaves de `djangom.documentos.pdf.CAMPOS_EMISOR`."""
    return {
        "nombre": organizacion.nombre,
        "razon_social": organizacion.razon_social,
        "rfc": organizacion.rfc,
        "regimen": organizacion.regimen,
        "cp": organizacion.cp,
        "direccion": organizacion.direccion,
        "telefono": organizacion.telefono,
        "correo": organizacion.correo,
        "sitio": organizacion.sitio,
        "logo": organizacion.logo,
        "leyenda": organizacion.leyenda,
        "color": organizacion.color,
    }


def emisor_de(documento) -> dict | None:
    """Los datos de la organización del documento; None (el emisor global) si el documento no tiene. Lo que no lleva el
    campo, como un estado de cuenta, sale de la activa o de la única."""
    if hasattr(documento, "organizacion_id"):
        organizacion = documento.organizacion
    else:
        organizacion = para_alta(None, exigir=False)
    return None if organizacion is None else datos_de(organizacion)
