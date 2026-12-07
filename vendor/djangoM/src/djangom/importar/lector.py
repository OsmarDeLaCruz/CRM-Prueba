"""Lectura robusta de un .xlsx: lo que sea que suba el usuario termina en filas o en un ErrorDeArchivo claro, nunca en 500.

- Solo lectura y sin evaluar nada: openpyxl en `read_only` y `data_only` (el valor que Excel guardó, no la fórmula).
  Una fórmula sin valor guardado (el libro lo armó un programa y nadie lo abrió en Excel) no se lee como celda
  vacía: llega como `CeldaInvalida`, igual que un error de Excel (#N/A, #¡DIV/0!), y la columna lo reporta.
- Las dimensiones que declara la hoja no se creen (un generador escribe «A1» y se perdían filas; otro, A1:Z1048576 y
  se recorrían un millón de filas vacías): se leen las filas que de verdad están en el archivo.
- Celdas combinadas: el valor de la esquina se copia a todo el rango (en `read_only` openpyxl no las ve). Un rango de
  más de 10 000 celdas se ignora; y en toda la hoja caben IMPORTAR_MAX_COMBINADAS rangos (5000) e
  IMPORTAR_MAX_CELDAS_COMBINADAS celdas cubiertas (100 000): pasarse es ErrorDeArchivo, porque un .xlsx de pocos KB
  puede declarar miles de rangos y copiar cada uno cuesta memoria y CPU.
- Límites con `djangom.conf.ajuste`: IMPORTAR_MAX_BYTES (10 MB) del archivo e IMPORTAR_MAX_BYTES_DESCOMPRIMIDO
  (100 MB) de su contenido, contra un zip que se infla al abrirlo. El de filas lo aplica la importación.

De cimejal (`importar_empresas._filas_xlsx`) y Creativo (`importar_excel.filas`).
"""

import io
import itertools
import re
import zipfile
from xml.etree import ElementTree

from djangom.conf import ajuste

# Errores que Excel guarda como valor de una celda; con data_only llegan como texto.
ERRORES_DE_EXCEL = {
    "#NULL!", "#DIV/0!", "#VALUE!", "#REF!", "#NAME?", "#NUM!", "#N/A", "#GETTING_DATA", "#SPILL!", "#CALC!",
    "#¡NULO!", "#¡DIV/0!", "#¡VALOR!", "#¡REF!", "#¿NOMBRE?", "#¡NUM!", "#N/D",
}  # fmt: skip
FIRMA_ZIP = b"PK\x03\x04"
FIRMA_OLE = b"\xd0\xcf\x11\xe0"  # .xls de Excel 97-2003, o un .xlsx protegido con contraseña
MERGE = re.compile(r"^\$?([A-Z]{1,3})\$?(\d+):\$?([A-Z]{1,3})\$?(\d+)$")


class ErrorDeArchivo(Exception):
    """El archivo entero no se puede leer: no es .xlsx, está dañado, es muy grande o le falta la hoja."""


class CeldaInvalida:
    """Una celda que trae algo que no es un dato: una fórmula sin valor guardado o un error de Excel."""

    def __init__(self, texto: str, motivo: str):
        self.texto = texto
        self.motivo = motivo

    def __str__(self) -> str:
        return self.texto

    def __repr__(self) -> str:
        return f"CeldaInvalida({self.texto!r})"

    def __eq__(self, otro) -> bool:
        return isinstance(otro, CeldaInvalida) and (self.texto, self.motivo) == (otro.texto, otro.motivo)

    def __hash__(self) -> int:
        return hash((self.texto, self.motivo))


def _mb(n: int) -> str:
    return f"{n / 1024 / 1024:.0f} MB"


def leer_bytes(archivo) -> bytes:
    """Los bytes de una ruta, de bytes o de un archivo abierto (UploadedFile), sin leer más del límite."""
    maximo = ajuste("IMPORTAR_MAX_BYTES", 10 * 1024 * 1024)
    if isinstance(archivo, bytes | bytearray):
        datos = bytes(archivo)
    elif hasattr(archivo, "read"):
        if getattr(archivo, "size", None) and archivo.size > maximo:
            raise ErrorDeArchivo(f"El archivo pesa más de {_mb(maximo)}: divídelo en varios y súbelos por separado.")
        if hasattr(archivo, "seek"):
            archivo.seek(0)
        datos = archivo.read(maximo + 1)
    else:
        try:
            with open(archivo, "rb") as abierto:
                datos = abierto.read(maximo + 1)
        except OSError as error:
            raise ErrorDeArchivo(f"No pude abrir el archivo: {error.strerror or error}.") from None
    if len(datos) > maximo:
        raise ErrorDeArchivo(f"El archivo pesa más de {_mb(maximo)}: divídelo en varios y súbelos por separado.")
    return datos


def revisar_firma(datos: bytes):
    """Antes de dárselo a openpyxl: que sea un zip, y que su contenido no se infle al abrirlo."""
    if not datos:
        raise ErrorDeArchivo("El archivo está vacío.")
    if datos.startswith(FIRMA_OLE):
        raise ErrorDeArchivo(
            "Es un Excel viejo (.xls) o un libro protegido con contraseña. Ábrelo en Excel, quítale la contraseña si "
            "la tiene y guárdalo como «Libro de Excel (.xlsx)»."
        )
    if not datos.startswith(FIRMA_ZIP):
        raise ErrorDeArchivo("No es un archivo de Excel (.xlsx). Si es un CSV, ábrelo en Excel y guárdalo como .xlsx.")
    try:
        with zipfile.ZipFile(io.BytesIO(datos)) as comprimido:
            total = sum(info.file_size for info in comprimido.infolist())
    except (zipfile.BadZipFile, ValueError, OSError):
        raise ErrorDeArchivo(
            "El archivo de Excel está dañado: ábrelo en Excel, guárdalo de nuevo y vuelve a subirlo."
        ) from None
    if total > ajuste("IMPORTAR_MAX_BYTES_DESCOMPRIMIDO", 100 * 1024 * 1024):
        raise ErrorDeArchivo("El archivo es demasiado grande por dentro: divídelo en varios y súbelos por separado.")


def _columna(letras: str) -> int:
    numero = 0
    for letra in letras:
        numero = numero * 26 + ord(letra) - 64
    return numero


class LibroXlsx:
    """Un .xlsx abierto para leer sus hojas fila por fila. Usar con `with` (cierra el zip al salir)."""

    def __init__(self, archivo):
        datos = leer_bytes(archivo)
        revisar_firma(datos)
        from openpyxl import load_workbook

        try:
            # Dos lecturas en paralelo: la de valores y la de fórmulas, para distinguir una fórmula sin valor guardado
            # de una celda vacía. Ninguna evalúa nada.
            self._valores = load_workbook(io.BytesIO(datos), read_only=True, data_only=True)
            self._formulas = load_workbook(io.BytesIO(datos), read_only=True, data_only=False)
        except Exception:  # openpyxl lanza KeyError, InvalidFileException, ValueError…
            raise ErrorDeArchivo(
                "No pude leerlo como Excel (.xlsx): puede estar dañado o ser otro tipo de archivo. "
                "Ábrelo en Excel y guárdalo como «Libro de Excel (.xlsx)»."
            ) from None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.cerrar()

    def cerrar(self):
        for libro in (getattr(self, "_valores", None), getattr(self, "_formulas", None)):
            if libro is not None:
                libro.close()

    @property
    def hojas(self) -> list[str]:
        return list(self._valores.sheetnames)

    def hoja(self, nombre: str):
        if nombre not in self._valores.sheetnames:
            disponibles = ", ".join(f"«{h}»" for h in self._valores.sheetnames)
            raise ErrorDeArchivo(f"El libro no tiene la hoja «{nombre}». Trae: {disponibles}.")
        return nombre

    def _combinadas(self, hoja) -> dict[tuple[int, int], tuple[int, int]]:
        """{(fila, columna): (fila, columna) de la esquina} de cada celda de un rango combinado que no es la esquina."""
        try:
            fuente = hoja._get_source()  # en read_only openpyxl no expone las combinadas: se leen del XML
        except Exception:
            return {}
        mapa = {}
        max_rangos = int(ajuste("IMPORTAR_MAX_COMBINADAS", 5_000))
        max_celdas = int(ajuste("IMPORTAR_MAX_CELDAS_COMBINADAS", 100_000))
        rangos = 0
        try:
            with fuente:
                for _, elemento in ElementTree.iterparse(fuente):
                    if elemento.tag.endswith("}mergeCell"):
                        m = MERGE.match(elemento.get("ref", ""))
                        if m:
                            rangos += 1
                            if rangos > max_rangos:
                                raise ErrorDeArchivo(
                                    f"La hoja trae más de {max_rangos} rangos de celdas combinadas: quita las "
                                    "combinaciones (Inicio > Combinar y centrar) y vuelve a subirla."
                                )
                            c1, f1, c2, f2 = _columna(m[1]), int(m[2]), _columna(m[3]), int(m[4])
                            area = (f2 - f1 + 1) * (c2 - c1 + 1)
                            if area <= 10_000 and len(mapa) + area - 1 > max_celdas:
                                raise ErrorDeArchivo(
                                    f"La hoja trae más de {max_celdas} celdas combinadas en total: quita las combinaciones "
                                    "(Inicio > Combinar y centrar) y vuelve a subirla."
                                )
                            if area <= 10_000:
                                for fila in range(f1, f2 + 1):
                                    for col in range(c1, c2 + 1):
                                        if (fila, col) != (f1, c1):
                                            mapa[(fila, col)] = (f1, c1)
                    if not elemento.tag.endswith("}mergeCells"):
                        elemento.clear()
        except ElementTree.ParseError:
            raise ErrorDeArchivo(
                "La hoja está dañada: ábrela en Excel, guárdala de nuevo y vuelve a subirla."
            ) from None
        return mapa

    def filas(self, nombre: str):
        """(número de fila como en Excel, tupla de valores) de cada fila que trae el archivo, desde la 1."""
        valores, formulas = self._valores[nombre], self._formulas[nombre]
        por_fila: dict[int, list[tuple[int, tuple[int, int]]]] = {}
        for (f, col), esquina in self._combinadas(valores).items():
            por_fila.setdefault(f, []).append((col, esquina))
        esquinas = {esquina for lista in por_fila.values() for _, esquina in lista}
        leidas: dict[tuple[int, int], object] = {}
        for hoja in (valores, formulas):
            hoja.reset_dimensions()
        try:
            pares = itertools.zip_longest(
                valores.iter_rows(min_row=1, min_col=1, values_only=True),
                formulas.iter_rows(min_row=1, min_col=1, values_only=True),
                fillvalue=(),
            )
            for numero, (fila, formula) in enumerate(pares, start=1):
                celdas = []
                for col, valor in enumerate(fila, start=1):
                    crudo = formula[col - 1] if col - 1 < len(formula) else None
                    if valor is None and isinstance(crudo, str) and crudo.startswith("="):
                        valor = CeldaInvalida(crudo, "formula")
                    elif isinstance(valor, str) and valor.strip().upper() in ERRORES_DE_EXCEL:
                        valor = CeldaInvalida(valor.strip(), "error")
                    if (numero, col) in esquinas:
                        leidas[(numero, col)] = valor
                    celdas.append(valor)
                for col, esquina in por_fila.get(numero, ()):
                    while len(celdas) < col:
                        celdas.append(None)
                    if celdas[col - 1] is None:
                        celdas[col - 1] = leidas.get(esquina)
                yield numero, tuple(celdas)
        except ErrorDeArchivo:
            raise
        except Exception:  # XML dañado dentro de un zip sano
            raise ErrorDeArchivo(
                "La hoja está dañada: ábrela en Excel, guárdala de nuevo y vuelve a subirla."
            ) from None
