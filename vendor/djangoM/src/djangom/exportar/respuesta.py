"""Respuestas HTTP de descarga: nombre de archivo con el sufijo del periodo y Content-Disposition con acentos.

Content-Disposition lleva `filename` en ASCII (los navegadores viejos) y `filename*` en UTF-8 (RFC 5987/6266) cuando el
nombre tiene acentos. Un nombre con «/», «:» o comillas armaba una descarga inválida (Creativo N39).
"""

import re
import unicodedata
from collections.abc import Sequence
from datetime import date
from urllib.parse import quote

from django.http import HttpResponse

from .excel import CONTENT_TYPE as CONTENT_TYPE_EXCEL
from .excel import generar_excel
from .pdf import CONTENT_TYPE as CONTENT_TYPE_PDF
from .pdf import generar_pdf
from .tabla import Tabla, lista_de_tablas

PROHIBIDOS = re.compile(r'[\x00-\x1f\x7f/\\:*?"<>|]+')


def nombre_archivo(base: str, extension: str, periodo=None, *, fecha: date | None = None) -> str:
    """'Ventas por mes-2026-T3.xlsx': la base sin caracteres prohibidos, el sufijo del periodo (`Periodo.sufijo`) y,
    si se da, la fecha. Los acentos se conservan (los lleva `filename*`)."""
    limpio = re.sub(r"\s+", " ", PROHIBIDOS.sub("-", unicodedata.normalize("NFC", str(base)))).strip(" .-") or "archivo"
    partes = [limpio]
    if periodo is not None and getattr(periodo, "sufijo", ""):
        partes.append(periodo.sufijo)
    if fecha is not None:
        partes.append(f"{fecha:%Y-%m-%d}")
    return f"{'-'.join(partes)}.{extension.lstrip('.')}"


def _ascii(nombre: str) -> str:
    """'Año fiscal-2026.xlsx' → 'Ano fiscal-2026.xlsx': sin acentos y solo lo que va seguro entre comillas."""
    sin_acentos = unicodedata.normalize("NFKD", nombre).encode("ascii", "ignore").decode("ascii")
    seguro = re.sub(r"[^A-Za-z0-9 ._()-]+", "-", sin_acentos)
    return re.sub(r" {2,}", " ", re.sub(r"-{2,}", "-", seguro)).strip(" -") or "archivo"


def disposicion(nombre: str, *, adjunto: bool = True) -> str:
    """El valor de Content-Disposition: `filename` siempre; `filename*` cuando el nombre no es ASCII seguro."""
    tipo = "attachment" if adjunto else "inline"
    seguro = _ascii(nombre)
    if seguro == nombre:
        return f'{tipo}; filename="{nombre}"'
    return f"{tipo}; filename=\"{seguro}\"; filename*=UTF-8''{quote(nombre, safe='')}"


def descarga(contenido: bytes, nombre: str, content_type: str, *, adjunto: bool = True) -> HttpResponse:
    respuesta = HttpResponse(contenido, content_type=content_type)
    respuesta["Content-Disposition"] = disposicion(nombre, adjunto=adjunto)
    return respuesta


def _periodo(tablas, periodo):
    """El periodo dado o, si no, el de la primera tabla que lo traiga (la tabla se define una sola vez)."""
    if periodo is not None:
        return periodo
    return next((t.periodo for t in lista_de_tablas(tablas) if t.periodo is not None), None)


def respuesta_excel(
    tablas: Tabla | Sequence[Tabla],
    nombre: str,
    *,
    periodo=None,
    fecha: date | None = None,
    adjunto: bool = True,
    **opciones,
) -> HttpResponse:
    """Descarga .xlsx. Opciones: las de `generar_excel` (metadatos, titulo, cabecera)."""
    archivo = nombre_archivo(nombre, "xlsx", _periodo(tablas, periodo), fecha=fecha)
    return descarga(generar_excel(tablas, **opciones), archivo, CONTENT_TYPE_EXCEL, adjunto=adjunto)


def respuesta_pdf(
    tablas: Tabla | Sequence[Tabla],
    nombre: str,
    *,
    periodo=None,
    fecha: date | None = None,
    adjunto: bool = True,
    **opciones,
) -> HttpResponse:
    """Descarga .pdf. Opciones: las de `generar_pdf` (titulo, subtitulo, figuras, metadatos, orientacion, css_extra).
    Sin WeasyPrint lanza `DependenciaFaltante`: la vista decide si responde 503 o vuelve con un aviso."""
    archivo = nombre_archivo(nombre, "pdf", _periodo(tablas, periodo), fecha=fecha)
    return descarga(generar_pdf(tablas, **opciones), archivo, CONTENT_TYPE_PDF, adjunto=adjunto)
