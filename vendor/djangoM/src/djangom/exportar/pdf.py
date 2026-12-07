"""Salida PDF (WeasyPrint): plantilla `djangom/exportar/tabla_pdf.html` con el CSS de impresión del módulo.

Portado de cimejal (crm/reportes/pdf.py: plantilla + CSS, pie con «Página X de Y», sin recursos de red) y Creativo
(crm/pdf.py: carga perezosa). WeasyPrint se importa al generar el PDF: el resto del CRM funciona aunque falte.
Las gráficas de `djangom.graficas` son SVG en línea: van como `Figura` y no piden nada a la red.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from django.template.loader import render_to_string
from django.utils.safestring import SafeString, mark_safe

from djangom.conf import ajuste

from ._dependencias import weasyprint
from .tabla import Metadatos, Tabla, lista_de_tablas, texto
from .turno import turno

CONTENT_TYPE = "application/pdf"
PLANTILLA = "djangom/exportar/tabla_pdf.html"
CSS = Path(__file__).resolve().parent / "static/djangom/exportar/tabla_pdf.css"
ORIENTACIONES = {"horizontal": "landscape", "vertical": "portrait"}


@dataclass(frozen=True)
class Figura:
    """Una gráfica arriba de las tablas: `svg` de `djangom.graficas` (SafeString; un str se escapa)."""

    titulo: str
    svg: SafeString | str
    nota: str = ""


@lru_cache(maxsize=1)
def _css_base() -> str:
    return CSS.read_text(encoding="utf-8")


def texto_pie(texto_libre: str) -> str:
    """Pie de página para @page: sin comillas, diagonales, < ni > ni saltos (va dentro de una cadena CSS)."""
    return re.sub(r"\s+", " ", re.sub(r"[\"'\\<>\r\n]+", " ", texto_libre)).strip()


def _presentar(tabla: Tabla) -> dict:
    """La tabla lista para la plantilla: columnas del PDF, celdas como texto con su clase y totales."""
    columnas = tabla.columnas_de("pdf")
    if not columnas:
        raise ValueError(f"La tabla {tabla.titulo!r} no tiene columnas para el PDF")
    clases = []
    for c in columnas:
        clase = [f"dm-{c.alinear}"]
        if c.numerica or c.tipo in ("fecha", "fecha_hora"):
            clase.append("dm-nw")
        if c.envolver:
            clase.append("dm-envolver")
        clases.append(" ".join(clase))
    filas = [[{"texto": texto(tabla.valor(f, c), c), "clase": k} for c, k in zip(columnas, clases, strict=True)]
             for f in tabla.filas]  # fmt: skip
    totales = None
    if tabla.totales is not None:
        totales = [{"texto": texto(tabla.total(c), c), "clase": k} for c, k in zip(columnas, clases, strict=True)]
    encabezados = [{"titulo": c.titulo, "clase": k} for c, k in zip(columnas, clases, strict=True)]
    nota = " ".join(p for p in (tabla.aviso_de_corte, tabla.nota) if p)
    return {"tabla": tabla, "columnas": encabezados, "filas": filas, "totales": totales, "nota": nota}


def contexto_pdf(
    tablas: Tabla | Sequence[Tabla],
    *,
    titulo: str = "",
    subtitulo: str = "",
    figuras: Sequence[Figura] = (),
    metadatos: Metadatos | None = None,
    orientacion: str = "horizontal",
    css_extra: str = "",
) -> dict:
    lista = lista_de_tablas(tablas)
    if orientacion not in ORIENTACIONES:
        raise ValueError(f"Orientación desconocida: {orientacion!r} (válidas: {', '.join(ORIENTACIONES)})")
    titulo = titulo or lista[0].titulo
    subtitulo = subtitulo or next((t.texto_periodo for t in lista if t.texto_periodo), "")
    generado = metadatos.texto if metadatos else ""
    papel = ajuste("EXPORTAR_PDF_PAPEL", "letter")
    return {
        "titulo": titulo,
        "subtitulo": subtitulo,
        "generado": generado,
        "filtros": metadatos.pares if metadatos else [],
        "figuras": list(figuras),
        "tablas": [_presentar(t) for t in lista],
        # El CSS es del módulo y del proyecto (confiables); el pie, saneado: los dos van crudos dentro de <style>.
        "css": mark_safe(_css_base()),
        "css_extra": mark_safe(css_extra),
        "pagina": mark_safe(f"{re.sub(r'[^a-zA-Z0-9 ]', '', papel)} {ORIENTACIONES[orientacion]}"),
        "pie": mark_safe(texto_pie(" · ".join(p for p in (titulo, generado) if p))),
    }


def html_pdf(tablas: Tabla | Sequence[Tabla], **opciones) -> str:
    """El HTML del PDF (se puede probar y ver en el navegador sin WeasyPrint). Opciones: las de `contexto_pdf`."""
    return render_to_string(PLANTILLA, contexto_pdf(tablas, **opciones))


def _fetcher(modulo):
    """Solo `data:` (imágenes embebidas): nada de red ni de archivos del servidor en el PDF."""
    if hasattr(modulo, "URLFetcher"):
        return modulo.URLFetcher(allowed_protocols={"data"})

    def fetcher(url, *args, **kwargs):  # WeasyPrint sin URLFetcher: el fetcher es una función
        if not url.startswith("data:"):
            raise ValueError(f"Recurso no permitido en el PDF: {url}")
        return modulo.default_url_fetcher(url, *args, **kwargs)

    return fetcher


def html_a_pdf(html: str) -> bytes:
    """Convierte HTML a PDF con WeasyPrint, sin recursos de red ni archivos locales."""
    modulo = weasyprint()
    with turno():
        return modulo.HTML(string=html, url_fetcher=_fetcher(modulo)).write_pdf()


def generar_pdf(tablas: Tabla | Sequence[Tabla], **opciones) -> bytes:
    """El PDF de una o varias tablas. Opciones: titulo, subtitulo, figuras, metadatos, orientacion, css_extra."""
    return html_a_pdf(html_pdf(tablas, **opciones))
