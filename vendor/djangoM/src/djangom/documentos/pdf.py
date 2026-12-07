"""Lo común de los PDF de documentos: los datos del emisor, la hoja de estilos en línea y el desglose de impuestos.

Cada módulo arma su plantilla y su contexto; el HTML pasa a PDF con djangom.exportar.html_a_pdf (WeasyPrint, extra
`pdf`; sin él lanza `DependenciaFaltante`).
"""

from functools import lru_cache
from pathlib import Path

from django.utils.module_loading import import_string
from django.utils.safestring import SafeString, mark_safe

from djangom import color as colores
from djangom.conf import ajuste
from djangom.formato import porcentaje
from djangom.impuestos.calculo import IEPS, ISR, IVA

CSS = Path(__file__).resolve().parent / "static/djangom/documentos/pdf.css"
NOMBRES = {IVA: "IVA", IEPS: "IEPS", ISR: "ISR"}
CAMPOS_EMISOR = (
    "nombre",
    "razon_social",
    "rfc",
    "regimen",
    "cp",
    "direccion",
    "telefono",
    "correo",
    "sitio",
    "logo",
    "leyenda",
    "color",
)
# VENTAS_EMISOR es la llave que usaban ventas, compras y pagos antes de DOCUMENTOS_EMISOR: se sigue leyendo.
LLAVES_EMISOR = ("DOCUMENTOS_EMISOR", "VENTAS_EMISOR")


def emisor(*propios: str, documento=None) -> dict:
    """Los datos de la empresa con todas las llaves de CAMPOS_EMISOR (vacías si el proyecto no las dio).

    Con `documento` y DJANGOM["DOCUMENTOS_EMISOR_DE"] (ruta punteada a `f(documento) -> dict | None`) manda lo que esa
    función devuelva si no es vacío: un CRM con varias razones sociales emite cada documento con la suya. Si no, de la
    primera llave de DJANGOM que traiga algo entre `propios` (p. ej. «PAGOS_EMISOR»), DOCUMENTOS_EMISOR y VENTAS_EMISOR.
    """
    datos = _emisor_del_documento(documento)
    if not datos:
        datos = next((valor for llave in (*propios, *LLAVES_EMISOR) if (valor := ajuste(llave, None))), {})
    return {**dict.fromkeys(CAMPOS_EMISOR, ""), **datos}


def _emisor_del_documento(documento) -> dict | None:
    ruta = ajuste("DOCUMENTOS_EMISOR_DE", None)
    if documento is None or not ruta:
        return None
    return (import_string(ruta) if isinstance(ruta, str) else ruta)(documento)


@lru_cache(maxsize=1)
def _texto_css() -> str:
    return CSS.read_text(encoding="utf-8")


def css() -> SafeString:
    """pdf.css para ir en línea dentro del HTML: WeasyPrint no pide hojas de estilo a la red."""
    return mark_safe(_texto_css())  # noqa: S308 - el CSS es del módulo


def acentos(color: str) -> SafeString | str:
    """El `<style>` que pone `color` (el del emisor, «#rrggbb») en los acentos del PDF: la línea bajo el encabezado, el
    tipo de documento y la cabecera de la tabla. Blanco sobre el color si contrasta AA; si no, sobre su variante
    oscurecida. Sin color o con uno inválido, nada: el PDF queda como sin emisor de color."""
    try:
        marca = colores.normalizar(color)
    except ValueError:
        return ""
    fondo = colores.oscurecer_hasta(marca)
    return mark_safe(  # noqa: S308 - solo lleva colores ya normalizados
        f"<style>:root {{ --dm-primario: {fondo}; }}\n"
        f".dm-doc-cabeza {{ border-bottom-color: {marca}; }}\n"
        f".dm-doc-tabla th {{ background: {fondo}; color: #fff; border-bottom-color: {fondo}; }}</style>"
    )


def desglose(calculado) -> list[tuple[str, object, bool]]:
    """[(«IVA 16 %», importe, False), («Retención de ISR», importe, True)…] del DocumentoCalculado, en el orden del
    CFDI; el tercero dice si se resta. El exento no lleva importe y no se lista."""
    if calculado is None:
        return []
    lineas = [
        (f"{NOMBRES.get(t.impuesto, t.impuesto)} {porcentaje(t.tasa, 4)}", t.importe, False)
        for t in calculado.traslados
        if t.importe is not None
    ]
    lineas += [(f"Retención de {NOMBRES.get(r.impuesto, r.impuesto)}", r.importe, True) for r in calculado.retenciones]
    return lineas
