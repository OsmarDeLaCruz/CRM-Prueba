"""Piezas comunes de las pantallas de actas y remisiones: PDF, imágenes en línea y consultas de filtros."""

import base64
import mimetypes

from django.http import HttpResponse
from django.template.loader import render_to_string
from djangom.documentos.pdf import css as css_documentos
from djangom.documentos.pdf import emisor
from djangom.exportar import disposicion
from djangom.web.vistas import responder


def data_url(archivo) -> str:
    """Un ImageField o FileField como `data:` para el PDF (WeasyPrint no pide nada por URL). Vacío si no se lee."""
    if not archivo:
        return ""
    try:
        with archivo.open("rb") as f:
            contenido = f.read()
    except (OSError, ValueError):
        return ""
    tipo = mimetypes.guess_type(archivo.name)[0] or "image/png"
    return f"data:{tipo};base64,{base64.b64encode(contenido).decode('ascii')}"


def consulta_sin(request, quitar: set[str]) -> str:
    q = request.GET.copy()
    for clave in quitar:
        q.pop(clave, None)
    return q.urlencode()


def responder_pdf(request, documento, plantilla: str, contexto: dict, nombre: str, defecto: str):
    """El PDF del documento con el emisor de su razón social. ?html=1 da el HTML (para revisarlo sin WeasyPrint);
    ?descargar=1 lo baja en vez de abrirlo."""
    html = render_to_string(plantilla, {"emisor": emisor(documento=documento), "css": css_documentos(), **contexto},
                            request=request)  # fmt: skip
    if request.GET.get("html"):
        return HttpResponse(html)
    from djangom.exportar import DependenciaFaltante, html_a_pdf

    try:
        contenido = html_a_pdf(html)
    except (DependenciaFaltante, OSError) as error:
        return responder(request, defecto, f"No se pudo generar el PDF: {error}", ok=False)
    respuesta = HttpResponse(contenido, content_type="application/pdf")
    respuesta["Content-Disposition"] = disposicion(nombre, adjunto=bool(request.GET.get("descargar")))
    return respuesta


def mensaje_de(error) -> str:
    """El texto para el usuario de un ValidationError (de un servicio)."""
    return " ".join(error.messages) if hasattr(error, "messages") else str(error)


def errores_a_form(form, error) -> None:
    """Pasa un ValidationError de un servicio a los campos del form que existan; lo demás, como error general."""
    if hasattr(error, "error_dict"):
        for campo, lista in error.message_dict.items():
            form.add_error(campo if campo in form.fields else None, lista)
    else:
        form.add_error(None, error.messages)
