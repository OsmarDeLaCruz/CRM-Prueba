"""Color en hexadecimal: contraste WCAG 2 (luminancia relativa) y mezclas, para derivar tokens --dm-* de un color de marca.

Puro, sin Django. Los colores van como «#rrggbb»; `normalizar` acepta mayúsculas y lanza ValueError con otro formato.
"""

import re

BLANCO = "#ffffff"
NEGRO = "#000000"
AA = 4.5  # texto normal, WCAG 2 nivel AA
_HEX = re.compile(r"^#[0-9a-fA-F]{6}$")


def normalizar(color: str) -> str:
    if not isinstance(color, str) or not _HEX.match(color.strip()):
        raise ValueError(f"Color inválido: {color!r}; va como #rrggbb.")
    return color.strip().lower()


def _rgb(color: str) -> tuple[int, int, int]:
    color = normalizar(color)
    return int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16)


def _hex(rgb) -> str:
    return "#" + "".join(f"{max(0, min(255, round(c))):02x}" for c in rgb)


def luminancia(color: str) -> float:
    """Luminancia relativa de WCAG 2: 0 el negro, 1 el blanco."""

    def canal(c: int) -> float:
        c /= 255
        return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (canal(c) for c in _rgb(color))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contraste(a: str, b: str) -> float:
    """Razón de contraste de WCAG 2, de 1 a 21; el orden no importa."""
    claro, oscuro = sorted((luminancia(a), luminancia(b)), reverse=True)
    return (claro + 0.05) / (oscuro + 0.05)


def mezclar(color: str, con: str, proporcion: float) -> str:
    """`proporcion` de `color` y el resto de `con`, canal por canal en sRGB (como color-mix in srgb)."""
    return _hex(p * proporcion + q * (1 - proporcion) for p, q in zip(_rgb(color), _rgb(con), strict=True))


def oscurecer_hasta(color: str, contra: str = BLANCO, minimo: float = AA) -> str:
    """`color` tal cual si ya contrasta `minimo` con `contra` (un fondo claro); si no, mezclado con negro en pasos de
    2 % hasta que llegue. Con un `contra` oscuro no hay garantía: oscurecer acerca los dos colores."""
    color = normalizar(color)
    resultado, paso = color, 0
    while contraste(resultado, contra) < minimo and paso < 50:
        paso += 1
        resultado = mezclar(color, NEGRO, 1 - paso * 0.02)
    return resultado
