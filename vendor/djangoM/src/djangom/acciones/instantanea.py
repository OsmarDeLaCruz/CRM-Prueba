"""Instantánea del catálogo: nombre → versión y huella del esquema de entrada, guardada en un JSON versionado.

Una prueba la compara con el catálogo vivo y falla si el esquema de una acción cambió sin subir su `version`, si una
acción desapareció (los nombres no cambian nunca) o si hay una nueva sin anotar. Para regenerarla a propósito:

    DJANGOM_INSTANTANEA=escribir uv run python runtests.py tests.test_acciones_instantanea

Regenerar no tapa un olvido: se niega mientras haya un esquema distinto con la misma versión.

La huella ignora `title`, `description` y `examples`: cambiar el texto que lee un agente no cambia lo que la acción
acepta. Lo demás (campos, tipos, obligatorios, valores por defecto, topes) sí cuenta.

shortcut: las acciones no declaran esquema de salida, así que solo se guarda el de entrada. Agregar la salida a la
huella cuando `Accion` declare `salida`.
"""

import hashlib
import json
from pathlib import Path

from . import registro

TEXTOS = {"title", "description", "examples"}


def _sin_textos(esquema, en_propiedades: bool = False):
    if isinstance(esquema, dict):
        return {
            k: _sin_textos(v, en_propiedades=k in ("properties", "$defs", "definitions") and not en_propiedades)
            for k, v in esquema.items()
            if en_propiedades or k not in TEXTOS
        }
    if isinstance(esquema, list):
        return [_sin_textos(v) for v in esquema]
    return esquema


def huella(definicion: registro.Accion) -> str:
    esquema = _sin_textos(definicion.esquema())
    texto = json.dumps(esquema, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(texto.encode()).hexdigest()[:16]


def tomar(prefijo: str = "djangom.") -> dict[str, dict]:
    """Las acciones cuya función vive bajo `prefijo` (las de pruebas no entran), por nombre."""
    return {
        a.nombre: {"version": a.version, "huella": huella(a)}
        for a in registro.todas()
        if (a.funcion.__module__ or "").startswith(prefijo)
    }


def leer(ruta: str | Path) -> dict[str, dict]:
    ruta = Path(ruta)
    return json.loads(ruta.read_text(encoding="utf-8")) if ruta.exists() else {}


def diferencias(guardada: dict[str, dict], viva: dict[str, dict]) -> dict[str, list[str]]:
    """`sin_subir`: esquema distinto con la misma versión (el error que la instantánea existe para atrapar);
    `bajadas`: versión menor que la guardada; `quitadas` y `nuevas`: nombres que faltan o sobran."""
    sin_subir, bajadas = [], []
    for nombre in sorted(set(guardada) & set(viva)):
        antes, ahora = guardada[nombre], viva[nombre]
        if ahora["version"] < antes["version"]:
            bajadas.append(f"{nombre}: v{antes['version']} → v{ahora['version']}")
        elif ahora["version"] == antes["version"] and ahora["huella"] != antes["huella"]:
            sin_subir.append(f"{nombre} v{ahora['version']}")
    return {
        "sin_subir": sin_subir,
        "bajadas": bajadas,
        "quitadas": sorted(set(guardada) - set(viva)),
        "nuevas": sorted(set(viva) - set(guardada)),
    }


def escribir(ruta: str | Path, viva: dict[str, dict]) -> None:
    guardada = leer(ruta)
    cambios = diferencias(guardada, viva)
    if cambios["sin_subir"] or cambios["bajadas"]:
        raise ValueError(
            "No se regenera: sube la versión de "
            + ", ".join(cambios["sin_subir"] + cambios["bajadas"])
            + " antes de escribir la instantánea."
        )
    texto = json.dumps(dict(sorted(viva.items())), indent=1, ensure_ascii=False, sort_keys=True)
    Path(ruta).write_text(texto + "\n", encoding="utf-8")
