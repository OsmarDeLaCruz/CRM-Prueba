"""El trazo de una firma: lo que manda el lienzo, cómo se valida y el SVG que sale de él.

El campo oculto del widget lleva un JSON:

    {"v": 1, "proporcion": 2.5,                         # ancho / alto del lienzo al firmar
     "trazos": [[[x, y, t], ...], ...],                 # x, y de 0 a 1 sobre el lienzo; t en ms desde el primer punto
     "capturada_en": "2026-11-15T10:04:31.120-06:00",   # hora del teléfono al terminar el último trazo
     "ubicacion": {"lat": 20.67, "lng": -103.35, "precision": 12}}   # solo si el CRM la pide (FIRMAS_UBICACION)

El servidor no confía en nada de eso: revisa tamaño, número de trazos y de puntos, tipos y rangos, y vuelve a armar el
trazo con números redondeados. La imagen nunca viene del cliente: `svg()` la dibuja con esos números, así que no puede
llevar script ni referencias externas.
"""

import json
import math
from dataclasses import dataclass
from datetime import datetime

from django.core.exceptions import ValidationError
from django.utils.dateparse import parse_datetime
from django.utils.html import escape
from django.utils.safestring import SafeString, mark_safe

from djangom.conf import ajuste

VERSION = 1
ALTO_SVG = 200
T_MAXIMO_MS = 30 * 60 * 1000  # una firma de más de media hora no es un trazo, es un lienzo olvidado


@dataclass(frozen=True)
class Captura:
    """Lo que dejó el widget, ya revisado: el trazo normalizado, la hora del teléfono y la ubicación (o None)."""

    trazo: dict
    capturada_en: datetime | None
    ubicacion: dict | None

    @property
    def puntos(self) -> int:
        return sum(len(t) for t in self.trazo["trazos"])


def max_kb() -> int:
    return int(ajuste("FIRMAS_MAX_KB", 128))


def max_puntos() -> int:
    return int(ajuste("FIRMAS_MAX_PUNTOS", 4000))


def max_trazos() -> int:
    return int(ajuste("FIRMAS_MAX_TRAZOS", 100))


def min_puntos() -> int:
    return int(ajuste("FIRMAS_MIN_PUNTOS", 5))


def _numero(valor, minimo: float, maximo: float, que: str) -> float:
    # Un entero JSON de cientos de dígitos no cabe en un float: math.isfinite lanzaría OverflowError. El int se compara
    # contra el rango tal cual (Python compara int con float sin convertir) y solo el float pasa por isfinite.
    if (
        isinstance(valor, bool)
        or not isinstance(valor, int | float)
        or (isinstance(valor, float) and not math.isfinite(valor))
    ):
        raise ValidationError(f"La firma trae un {que} que no es número.", code="malformado")
    if not minimo <= valor <= maximo:
        raise ValidationError(f"La firma trae un {que} fuera de rango.", code="malformado")
    return float(valor)


def _trazos(crudos) -> list[list[list[float | int]]]:
    if not isinstance(crudos, list):
        raise ValidationError("La firma no trae trazos.", code="malformado")
    if len(crudos) > max_trazos():
        raise ValidationError(f"La firma pasa de {max_trazos()} trazos.", code="gigante")
    trazos, total = [], 0
    for crudo in crudos:
        if not isinstance(crudo, list) or not crudo:
            raise ValidationError("La firma trae un trazo vacío o malformado.", code="malformado")
        total += len(crudo)
        if total > max_puntos():
            raise ValidationError(f"La firma pasa de {max_puntos()} puntos.", code="gigante")
        trazo = []
        for punto in crudo:
            if not isinstance(punto, list) or len(punto) != 3:
                raise ValidationError("La firma trae un punto malformado.", code="malformado")
            x = round(_numero(punto[0], 0, 1, "punto"), 4)
            y = round(_numero(punto[1], 0, 1, "punto"), 4)
            t = int(_numero(punto[2], 0, T_MAXIMO_MS, "tiempo"))
            trazo.append([x, y, t])
        trazos.append(trazo)
    if total < min_puntos():
        raise ValidationError("Falta la firma: dibújala en el recuadro.", code="vacio")
    return trazos


def _ubicacion(cruda) -> dict | None:
    if cruda in (None, {}) or not ajuste("FIRMAS_UBICACION", False):
        return None
    if not isinstance(cruda, dict) or set(cruda) - {"lat", "lng", "precision"}:
        raise ValidationError("La ubicación de la firma está malformada.", code="malformado")
    lat = round(_numero(cruda.get("lat"), -90, 90, "latitud"), 6)
    lng = round(_numero(cruda.get("lng"), -180, 180, "longitud"), 6)
    precision = cruda.get("precision")
    precision = None if precision is None else round(_numero(precision, 0, 1_000_000, "precisión"), 1)
    return {"lat": lat, "lng": lng, "precision": precision}


def _capturada_en(cruda) -> datetime | None:
    if cruda in (None, ""):
        return None
    try:
        momento = parse_datetime(cruda) if isinstance(cruda, str) and len(cruda) <= 40 else None
    except (ValueError, OverflowError):  # bien formada pero imposible: mes 13, offset +99:99
        momento = None
    if momento is None or momento.tzinfo is None:
        raise ValidationError("La hora del teléfono está malformada.", code="malformado")
    return momento


def validar(valor) -> Captura:
    """La captura revisada a partir del texto del campo oculto (o del dict que manda un agente). ValidationError con
    código «vacio», «gigante» o «malformado»."""
    if valor in (None, "", {}):
        raise ValidationError("Falta la firma: dibújala en el recuadro.", code="vacio")
    if isinstance(valor, str | bytes):
        if len(valor) > max_kb() * 1024:
            raise ValidationError(f"La firma pesa más de {max_kb()} KB.", code="gigante")
        try:
            valor = json.loads(valor)
        except (ValueError, RecursionError):
            raise ValidationError("La firma está malformada.", code="malformado") from None
    else:
        # El dict de un agente: llaves que no son texto, una referencia circular o un anidado más hondo que la pila no
        # se serializan, y son una firma malformada, no un 500.
        try:
            tamano = len(json.dumps(valor, default=str))
        except (TypeError, ValueError, RecursionError):
            raise ValidationError("La firma está malformada.", code="malformado") from None
        if tamano > max_kb() * 1024:
            raise ValidationError(f"La firma pesa más de {max_kb()} KB.", code="gigante")
    if not isinstance(valor, dict) or valor.get("v") != VERSION:
        raise ValidationError("La firma está malformada.", code="malformado")
    sobrantes = set(valor) - {"v", "proporcion", "trazos", "capturada_en", "ubicacion"}
    if sobrantes:
        raise ValidationError("La firma trae campos desconocidos.", code="malformado")
    proporcion = round(_numero(valor.get("proporcion"), 0.2, 10, "tamaño de lienzo"), 4)
    trazo = {"v": VERSION, "proporcion": proporcion, "trazos": _trazos(valor.get("trazos"))}
    return Captura(trazo, _capturada_en(valor.get("capturada_en")), _ubicacion(valor.get("ubicacion")))


def _n(valor: float) -> str:
    return f"{valor:.1f}".rstrip("0").rstrip(".")


def svg(trazo: dict, *, titulo: str = "", llenar: bool = False) -> SafeString:
    """El SVG de la firma, dibujado con los números del trazo guardado: sin texto del cliente salvo el título escapado,
    sin script y sin referencias externas. El color es `currentColor`: lo pone el CSS de quien lo muestra. Con `llenar`
    ocupa su caja: en el PDF no hay CSS que alcance al SVG en línea."""
    alto = ALTO_SVG
    ancho = round(alto * float(trazo["proporcion"]))
    caminos = []
    for puntos in trazo["trazos"]:
        x0, y0 = puntos[0][0] * ancho, puntos[0][1] * alto
        if len(puntos) == 1:  # un toque: un punto visible con la punta redonda
            caminos.append(f"M{_n(x0)} {_n(y0)}h0.1")
            continue
        resto = " ".join(f"{_n(x * ancho)} {_n(y * alto)}" for x, y, _ in puntos[1:])
        caminos.append(f"M{_n(x0)} {_n(y0)}L{resto}")
    titulo_svg = f"<title>{escape(titulo)}</title>" if titulo else ""
    medida = 'width="100%" height="100%"' if llenar else f'width="{ancho}" height="{alto}"'
    return mark_safe(
        f'<svg xmlns="http://www.w3.org/2000/svg" class="dm-firma-svg" viewBox="0 0 {ancho} {alto}" role="img"'
        f' {medida} preserveAspectRatio="xMidYMid meet">{titulo_svg}'
        f'<path d="{" ".join(caminos)}" fill="none" stroke="currentColor" stroke-width="3"'
        ' stroke-linecap="round" stroke-linejoin="round"/></svg>'
    )
