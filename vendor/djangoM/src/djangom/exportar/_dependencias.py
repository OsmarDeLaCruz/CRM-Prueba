"""Carga perezosa de openpyxl y WeasyPrint: el resto del CRM funciona aunque falte el extra o las librerías."""

import logging
import os
import sys


class DependenciaFaltante(ImportError):
    """Falta el extra de djangom (`excel` o `pdf`) o, para el PDF, las librerías de pango del sistema."""


def openpyxl():
    try:
        import openpyxl as modulo
    except ImportError as error:
        raise DependenciaFaltante(
            'Para exportar a Excel falta openpyxl: instala el extra «excel» de djangom ("djangom[excel] @ git+…").'
        ) from error
    return modulo


def weasyprint():
    """Importa WeasyPrint. En macOS con Homebrew, pango y gobject viven en /opt/homebrew/lib (en un contenedor los
    pone apt y no hace falta nada). Cimejal y Creativo: crm/reportes/pdf.py y crm/pdf.py."""
    if sys.platform == "darwin" and os.path.isdir("/opt/homebrew/lib"):
        os.environ.setdefault("DYLD_FALLBACK_LIBRARY_PATH", "/opt/homebrew/lib")
    # WeasyPrint anuncia cada paso en INFO y fontTools ~55 líneas por PDF: en los logs solo interesan avisos.
    logging.getLogger("weasyprint.progress").setLevel(logging.WARNING)
    logging.getLogger("fontTools").setLevel(logging.WARNING)
    try:
        import weasyprint as modulo
    except ImportError as error:
        raise DependenciaFaltante(
            'Para exportar a PDF falta WeasyPrint: instala el extra «pdf» de djangom ("djangom[pdf] @ git+…").'
        ) from error
    except OSError as error:
        raise DependenciaFaltante(
            f"WeasyPrint está instalado pero no encontró las librerías del sistema (pango, gobject): {error}"
        ) from error
    return modulo
