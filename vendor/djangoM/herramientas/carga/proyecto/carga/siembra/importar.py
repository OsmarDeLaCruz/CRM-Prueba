"""Importar contactos: archivos .xlsx de 500 filas para el importador de contactos que ya trae djangom.contactos.

- `importar_con_errores.xlsx`: 5 % de filas con error y 10 % de contactos que ya existen (con otro teléfono), el resto
  nuevos. No se puede confirmar (la vista no deja saltar filas con error): mide subir y vista previa, y que el
  confirmar rechace.
- `importar_limpio_<k>.xlsx` (12): 10 % de existentes y el resto nuevos con nombres propios de cada archivo, sin
  errores. Confirmarlos aplica de verdad; repetir uno que ya se aplicó da «sin cambios».

Los archivos se guardan junto a las muestras (la carpeta de --salida de sembrar_carga: el Contexto no la lleva, se
toma de la línea de comandos o de CARGA_SALIDA) y k6 los lee con open(..., "b").
"""

import os
import sys
from collections import Counter
from pathlib import Path

from openpyxl import Workbook

from djangom.contactos.models import Contacto
from djangom.texto import normalizar

from .base import Contexto

DEPENDE = ("contactos",)
FILAS = 500
LIMPIOS = 12
ENCABEZADOS = ["Nombre", "Tipo", "Nombre comercial", "Correo", "Teléfono", "Cliente", "Proveedor", "Notas", "Etiquetas"]


def carpeta_de_salida() -> Path:
    """--salida de sembrar_carga (o CARGA_SALIDA); sin ninguna, la misma que el comando: /datos."""
    argumentos = sys.argv
    for i, a in enumerate(argumentos):
        if a == "--salida" and i + 1 < len(argumentos):
            return Path(argumentos[i + 1])
        if a.startswith("--salida="):
            return Path(a.split("=", 1)[1])
    return Path(os.environ.get("CARGA_SALIDA", "/datos"))


def _unicos() -> list[tuple[str, str]]:
    """(nombre, tipo) de los contactos cuyo nombre es único sin acentos ni mayúsculas: los que la importación actualiza
    (un nombre que empata con varios es error de fila)."""
    filas = list(Contacto.objects.values_list("nombre", "tipo"))
    cuenta = Counter(normalizar(n) for n, _ in filas)
    return [(n, t) for n, t in filas if cuenta[normalizar(n)] == 1]


def _escribir(ruta: Path, filas: list[list]) -> None:
    libro = Workbook(write_only=True)
    hoja = libro.create_sheet("Contactos")
    hoja.append(ENCABEZADOS)
    for fila in filas:
        hoja.append(fila)
    libro.save(ruta)


def _telefono(a) -> str:
    return f"33{a.randint(10_000_000, 99_999_999)}"


def _archivo(ctx: Contexto, etiqueta: str, existentes: list[tuple[str, str]], con_errores: bool) -> list[list]:
    a = ctx.azar
    n_existentes = FILAS // 10
    n_errores = FILAS // 20 if con_errores else 0
    filas = []
    for nombre, tipo in a.sample(existentes, min(n_existentes, len(existentes))):
        filas.append([nombre, "Empresa" if tipo == "empresa" else "Persona", "", "", _telefono(a), "Sí", "No",
                      "actualizado por importación", ""])  # fmt: skip
    for i in range(FILAS - n_errores - len(filas)):
        nombre = f"Importada {etiqueta}-{i} {ctx.empresa()}"
        filas.append([nombre, "Empresa", nombre.split(" S.")[0], f"imp{etiqueta}-{i}@ejemplo.mx", _telefono(a), "Sí",
                      "Sí" if a.random() < 0.15 else "No", "", a.choice(["Industrial", "Comercial", ""])])  # fmt: skip
    errores = [
        lambda i: [f"Con error {etiqueta}-{i}", "Empresa", "", "correo-sin-arroba", _telefono(a), "Sí", "No", "", ""],
        lambda i: [f"Con error {etiqueta}-{i}", "Empresa", "", "", "12", "Sí", "No", "", ""],
        lambda i: [f"Con error {etiqueta}-{i}", "Galáctica", "", "", _telefono(a), "Sí", "No", "", ""],
        lambda i: ["", "Empresa", "", f"vacio{etiqueta}-{i}@ejemplo.mx", _telefono(a), "Sí", "No", "", ""],
        lambda i: [filas[0][0], "Empresa", "", "", _telefono(a), "Sí", "No", "", ""],  # llave repetida en el archivo
    ]
    for i in range(n_errores):
        filas.insert(a.randint(0, len(filas)), errores[i % len(errores)](i))
    return filas


def sembrar(ctx: Contexto) -> dict:
    salida = carpeta_de_salida()
    salida.mkdir(parents=True, exist_ok=True)
    existentes = _unicos()
    _escribir(salida / "importar_con_errores.xlsx", _archivo(ctx, "E", existentes, con_errores=True))
    for k in range(LIMPIOS):
        _escribir(salida / f"importar_limpio_{k}.xlsx", _archivo(ctx, f"L{k}", existentes, con_errores=False))
    return {
        "con_errores": "importar_con_errores.xlsx",
        "limpios": LIMPIOS,
        "filas": FILAS,
        "jefes": [u.username for u in ctx.jefes],  # importar pide contactos.administrar
        "palabras": ["perez", "industrial", "gomez sa", "logistica", "jose", "hernandez cruz", "quimica", "ana"],
    }
