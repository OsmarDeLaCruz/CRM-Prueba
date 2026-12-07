"""Tokens --dm-* del marco derivados del color de una razón social, para que botones, riel y foco lleven su marca.

Contraste con la luminancia relativa de WCAG 2 (djangom.color). djangoM no tiene tema oscuro: el claro deriva solo los
tokens que la marca toca; el oscuro (modo oscuro de la cuenta, 30 nov 2026) los reemplaza todos por una paleta oscura
con la marca aclarada hasta contrastar y un fondo que contempla el color que la cuenta eligió.
"""

from django.utils.html import format_html_join
from django.utils.safestring import SafeString, mark_safe
from djangom import color as colores
from djangom.color import AA, BLANCO, NEGRO


def tokens(color: str) -> dict[str, str]:
    """Los cinco tokens de marca para `color` («#rrggbb»). El primario y las tintas cumplen AA con su fondo."""
    marca = colores.normalizar(color)
    primario = colores.oscurecer_hasta(marca, BLANCO, AA)
    activo_fondo = colores.mezclar(marca, BLANCO, 0.10)
    return {
        "--dm-primario": primario,
        "--dm-primario-oscuro": colores.mezclar(primario, NEGRO, 0.80),
        "--dm-primario-tinta": BLANCO,
        "--dm-activo-fondo": activo_fondo,
        "--dm-activo-tinta": colores.oscurecer_hasta(primario, activo_fondo, AA),
    }


# Fondo del riel de djangoM (#1e232b) un poco más oscuro, para que el tinte de la marca no lo aclare de más.
RIEL_BASE = "#161a21"
RIEL_TINTA = "#c3cad4"


def tokens_riel(color: str) -> dict[str, str]:
    """El riel oscuro teñido con la marca y el monograma en su color (con letra blanca). Todo cumple AA: test_color."""
    marca = colores.normalizar(color)
    # Con 16 % de marca el fondo más claro posible (blanco) queda en #3b3f45: los rótulos siguen sobre 6:1.
    return {
        "--dm-riel-fondo": colores.mezclar(marca, RIEL_BASE, 0.16),
        "--dm-riel-tinta": RIEL_TINTA,
        "--dm-riel-activo": BLANCO,
        "--co-monograma-fondo": colores.oscurecer_hasta(marca, BLANCO, AA),
    }


# Fondo de las pantallas (--dm-fondo; las tarjetas siguen blancas). Con una empresa activa, un tono muy claro de su
# color; con «Todas», un crema cálido. La cuenta puede elegir el suyo: el color base se aclara igual, así que cualquiera
# deja legible el texto.
FONDO_TODAS = "#fbf6ea"
TINTE_EMPRESA = 0.06
TINTE_ELEGIDO = 0.14
# (clave, nombre, color base): las muestras del menú de cuenta.
FONDOS = (
    ("crema", "Crema", "#d9a441"), ("cielo", "Cielo", "#3b82c4"), ("menta", "Menta", "#2f9e6e"),
    ("lavanda", "Lavanda", "#7c5cc4"), ("rosa", "Rosa", "#d9608a"), ("arena", "Arena", "#a89070"),
    ("gris", "Gris", "#6b7280"),
)  # fmt: skip


def fondo(empresa: str = "", elegido: str = "") -> str:
    """El --dm-fondo: el de la cuenta si lo eligió; si no, el de la empresa activa; sin ella, el crema de «Todas»."""
    for base, tinte in ((elegido, TINTE_ELEGIDO), (empresa, TINTE_EMPRESA)):
        try:
            return colores.mezclar(colores.normalizar(base), BLANCO, tinte)
        except ValueError:
            continue
    return FONDO_TODAS


def declaraciones(color: str) -> SafeString:
    """«--dm-primario: #…; …» (marca y riel) para un bloque :root; vacío si no hay color o no es válido."""
    try:
        valores = tokens(color) | tokens_riel(color)
    except ValueError:
        return mark_safe("")
    return format_html_join(" ", "{}: {};", valores.items())


# Modo oscuro (tarea 25 del 30 de noviembre). Las tarjetas son la superficie; el fondo va detrás. Con «según la empresa»
# (lo predeterminado) el fondo es neutro: el tinte de la empresa o el crema de «Todas» no se contemplan. Con un color
# elegido, el fondo y la superficie se tiñen de él, muy poco, para que nada pierda contraste.
FONDO_OSCURO = "#0f1319"
SUPERFICIE_OSCURA = "#171c24"
TINTE_OSCURO_FONDO = 0.14
TINTE_OSCURO_SUPERFICIE = 0.08
TINTA_SOBRE_CLARO = "#0b0f14"

BASE_OSCURA = {
    "color-scheme": "dark",
    "--dm-tinta": "#e6e9ee",
    "--dm-tenue": "#a9b2bf",
    "--dm-apagado": "#7f8a98",
    "--dm-linea": "rgb(255 255 255 / .10)",
    "--dm-linea-fuerte": "rgb(255 255 255 / .18)",
    "--dm-hover": "rgb(255 255 255 / .06)",
    "--dm-seleccion": "rgb(255 255 255 / .10)",
    "--dm-neutro-fondo": "rgb(255 255 255 / .08)",
    "--dm-error-fondo": "rgb(248 113 113 / .14)",
    "--dm-error-tinta": "#ff9a92",
    "--dm-error-linea": "rgb(248 113 113 / .40)",
    "--dm-aviso-fondo": "rgb(251 191 36 / .13)",
    "--dm-aviso-tinta": "#f5c26b",
    "--dm-aviso-linea": "rgb(251 191 36 / .36)",
    "--dm-bien-fondo": "rgb(74 222 128 / .12)",
    "--dm-bien-tinta": "#7ee0a0",
    "--dm-bien-linea": "rgb(74 222 128 / .34)",
    "--dm-info-fondo": "rgb(96 165 250 / .14)",
    "--dm-info-tinta": "#8ebdfb",
    "--dm-sombra-1": "0 1px 2px rgb(0 0 0 / .5), 0 0 0 1px rgb(255 255 255 / .06)",
    "--dm-sombra-2": "0 4px 12px -2px rgb(0 0 0 / .55), 0 0 0 1px rgb(255 255 255 / .08)",
    "--dm-sombra-3": "0 24px 64px -16px rgb(0 0 0 / .7), 0 8px 20px -8px rgb(0 0 0 / .5), 0 0 0 1px rgb(255 255 255 / .1)",
}


def _elegido(color: str) -> str | None:
    try:
        return colores.normalizar(color) if color else None
    except ValueError:
        return None


def fondos_oscuros(elegido: str = "") -> tuple[str, str]:
    """(fondo, superficie) del modo oscuro: neutros, o teñidos con el color base que la cuenta eligió."""
    base = _elegido(elegido)
    if base is None:
        return FONDO_OSCURO, SUPERFICIE_OSCURA
    return (colores.mezclar(base, FONDO_OSCURO, TINTE_OSCURO_FONDO),
            colores.mezclar(base, SUPERFICIE_OSCURA, TINTE_OSCURO_SUPERFICIE))


def aclarar_hasta(color: str, contra: str, minimo: float = AA) -> str:
    """`color` tal cual si ya contrasta `minimo` con `contra` (un fondo oscuro); si no, mezclado con blanco en pasos de 2 %."""
    color = colores.normalizar(color)
    resultado, paso = color, 0
    while colores.contraste(resultado, contra) < minimo and paso < 50:
        paso += 1
        resultado = colores.mezclar(color, BLANCO, 1 - paso * 0.02)
    return resultado


def tokens_marca_oscura(color: str, superficie: str = SUPERFICIE_OSCURA) -> dict[str, str]:
    """La marca para el modo oscuro: el primario se aclara hasta leerse sobre la superficie (enlaces, botones) y su tinta
    es oscura o blanca, la que contraste más."""
    marca = colores.normalizar(color)
    primario = aclarar_hasta(marca, superficie, AA)
    tinta = max((TINTA_SOBRE_CLARO, BLANCO), key=lambda t: colores.contraste(primario, t))
    activo_fondo = colores.mezclar(marca, superficie, 0.24)
    return {
        "--dm-primario": primario,
        "--dm-primario-oscuro": colores.mezclar(primario, BLANCO, 0.82),
        "--dm-primario-tinta": tinta,
        "--dm-activo-fondo": activo_fondo,
        "--dm-activo-tinta": aclarar_hasta(primario, activo_fondo, AA),
    }


def declaraciones_oscuras(color: str, elegido: str = "") -> SafeString:
    """El :root del modo oscuro: paleta oscura, marca de la empresa aclarada, riel teñido y el fondo (neutro o con el color
    que eligió la cuenta). Sin color de empresa válido, solo la paleta."""
    fondo_, superficie = fondos_oscuros(elegido)
    valores = {**BASE_OSCURA, "--dm-fondo": fondo_, "--dm-superficie": superficie}
    try:
        valores |= tokens_marca_oscura(color, superficie) | tokens_riel(color)
    except ValueError:
        pass
    return format_html_join(" ", "{}: {};", valores.items())
