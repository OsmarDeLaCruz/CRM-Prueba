"""Normalización y formato de texto que se comportan igual en SQLite, en Postgres y en los archivos exportados.

De Creativo (crm/texto.py) y cimejal (crm/utils.py).
"""

import re
import unicodedata
from decimal import Decimal

# Un marcador de plantilla: «{nombre}». Lo de adentro no lleva llaves.
MARCADOR = re.compile(r"\{([^{}]*)\}")


def normalizar(texto: str) -> str:
    """Minúsculas, sin acentos y con espacios simples: «José  Pérez» → «jose perez».

    Quita las marcas (acento, tilde, diéresis) y deja la letra; lo que no se descompone («ß», «ø», «€») se queda. Es
    lo mismo que hace SinAcentos en la base, para que buscar en Python y en SQL dé lo mismo.
    """
    texto = unicodedata.normalize("NFKD", texto or "")
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    return " ".join(texto.lower().split())


def solo_digitos(texto: str) -> str:
    """Los dígitos ASCII del texto, seguidos: «(378) 555-0100» → «3785550100»."""
    return re.sub(r"[^0-9]", "", texto or "")


def entero_param(valor) -> int | None:
    """Id de un parámetro GET/POST: solo dígitos ASCII y a lo más 9 (cabe en cualquier entero de la base).

    `str.isdigit()` acepta '²' y números de 30 dígitos; los dos terminaban en error 500 (cimejal #27 / #60).
    """
    valor = str(valor or "").strip()
    return int(valor) if re.fullmatch(r"[0-9]{1,9}", valor) else None


def partes_resaltadas(texto: str, palabras) -> list[str]:
    """Trozos de `texto` que alternan sin marcar y marcado: «Papelería Pérez» → ['', 'Papel', 'ería Pérez'].

    Las posiciones pares van tal cual; las impares son lo que coincide con alguna de `palabras` (ya
    normalizadas con normalizar), sin acentos ni mayúsculas, igual que la búsqueda. Los trozos
    conservan el texto original (con sus acentos) y siempre son un número impar.
    """
    texto = texto or ""
    palabras = [p for p in (palabras or ()) if p]
    if not texto or not palabras:
        return [texto]
    # Texto normalizado letra por letra y, por cada carácter normalizado, su posición en el original.
    normal, origen = [], []
    for i, letra in enumerate(texto):
        base = " " if letra.isspace() else unicodedata.normalize("NFKD", letra)
        for c in "".join(c for c in base if not unicodedata.combining(c)).lower():
            normal.append(c)
            origen.append(i)
    normal = "".join(normal)
    tramos = []
    for palabra in palabras:
        inicio = normal.find(palabra)
        while inicio >= 0:
            tramos.append((origen[inicio], origen[inicio + len(palabra) - 1] + 1))
            inicio = normal.find(palabra, inicio + 1)
    if not tramos:
        return [texto]
    tramos.sort()
    unidos = [list(tramos[0])]
    for desde, hasta in tramos[1:]:
        if desde <= unidos[-1][1]:
            unidos[-1][1] = max(unidos[-1][1], hasta)
        else:
            unidos.append([desde, hasta])
    partes, pos = [], 0
    for desde, hasta in unidos:
        partes += [texto[pos:desde], texto[desde:hasta]]
        pos = hasta
    partes.append(texto[pos:])
    return partes


def marcadores(plantilla: str) -> list[str]:
    """Los marcadores de una plantilla, en orden y sin repetir: «Hola, {nombre} ({nombre})» → ["nombre"]."""
    return list(dict.fromkeys(MARCADOR.findall(plantilla or "")))


def rellenar(plantilla: str, valores: dict[str, str]) -> str:
    """Cambia cada «{clave}» conocida por su valor y deja lo demás tal cual.

    No es str.format: la plantilla la escribe un usuario, y «{0}» o «{nombre.__class__}» no deben evaluarse ni tumbar
    la pantalla. Un valor que trae llaves tampoco se vuelve a sustituir.
    """
    return MARCADOR.sub(lambda m: valores.get(m.group(1), m.group(0)), plantilla or "")


def numero(valor) -> str:
    """Cantidad legible: 1, 1,000 o 2.50 (sin los ceros que arrastra un Decimal de dos posiciones)."""
    if valor in (None, ""):
        return "—"
    v = Decimal(str(valor))
    return f"{v:,.0f}" if v == v.to_integral() else f"{v:,.2f}"


def oracion(texto: str) -> str:
    """`texto` con punto final, sin duplicarlo: una razón social que ya cierra en punto («S.A. de C.V.») al final de
    una frase daba «C.V..»."""
    texto = (texto or "").rstrip()
    return texto if not texto or texto[-1] in ".!?…" else f"{texto}."


def minuscula_inicial(texto: str) -> str:
    """Solo la primera letra en minúscula, para meter un título en una frase: «Factura A-88213» → «factura A-88213».
    `lower()` bajaba también el folio («a-88213»)."""
    return texto[:1].lower() + texto[1:] if texto else ""


def abreviar(texto: str, largo: int) -> str:
    """`texto` de a lo más `largo` caracteres, con «…» si se cortó (un rebanado pelado no avisaba que faltaba)."""
    texto = texto or ""
    return texto if len(texto) <= largo else texto[: max(largo - 1, 0)].rstrip() + "…"
