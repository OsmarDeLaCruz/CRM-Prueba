"""Lectura del catálogo oficial `catCFDI` del SAT (Excel .xls del Anexo 20), compartida por el generador y la carga.

La usan `herramientas/generar_sat.py` (que escribe `catalogos.py`) y `claves_prod_serv()` (que un proyecto llama para
llenar su propia tabla con las ~52 mil claves de productos y servicios). Necesita `xlrd`, que no es dependencia de
djangoM: quien lea el Excel lo trae (`uv run --with xlrd ...`).

El archivo viene de fuera: se abre en modo solo datos (xlrd no ejecuta macros ni fórmulas) y cada celda se trata como
texto o número, nunca como código.

Cada hoja del Excel tiene la misma forma: título, fila «Versión CFDI | Versión catálogo | Revisión catálogo | Fecha
publicación…», fila con esos valores, y luego un encabezado cuya primera celda es el nombre del catálogo
(`c_FormaPago`, `c_ClaveUnidad`…). Los datos son las filas siguientes con clave no vacía.
"""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, timedelta

# Los .xls usan el sistema de fechas de 1900: el serial 1 es 1900-01-01 y Excel cuenta un 29 de febrero de 1900 que
# no existió, así que para cualquier fecha posterior a marzo de 1900 el origen efectivo es 1899-12-30.
_ORIGEN_EXCEL = date(1899, 12, 30)

CLAVE_PROD_SERV_HOJA = "c_ClaveProdServ"
# Cada hoja escribe distinto el encabezado de fin de vigencia; se comparan en minúsculas y sin espacios.
_FIN_DE_VIGENCIA = {"fechafindevigencia", "fechadefindevigencia", "fechafinvigencia"}


@dataclass(frozen=True)
class Hoja:
    """Una hoja del catálogo: metadatos de versión, encabezado y filas de datos (valores crudos de cada celda)."""

    nombre: str
    version_catalogo: str
    revision_catalogo: str
    publicacion: date | None
    encabezado: tuple[str, ...]
    filas: tuple[tuple, ...]

    def version(self) -> str:
        """«versión 1, revisión 0, publicada 2026-10-14» (sin fecha si el SAT no la puso)."""
        texto = f"versión {self.version_catalogo}, revisión {self.revision_catalogo}"
        if self.publicacion:
            texto += f", publicada {self.publicacion.isoformat()}"
        return texto

    def vigentes(self) -> tuple[tuple, ...]:
        """Las filas sin fecha de fin de vigencia (las dadas de baja no se ofrecen para facturar)."""
        nombres = [c.lower().replace(" ", "") for c in self.encabezado]
        fin = next((i for i, c in enumerate(nombres) if c in _FIN_DE_VIGENCIA), None)
        if fin is None:
            raise ValueError(f"La hoja {self.nombre} no tiene columna de fin de vigencia.")
        return tuple(fila for fila in self.filas if not (len(fila) > fin and fecha_excel(fila[fin])))


def fecha_excel(valor) -> date | None:
    """Serial de fecha de Excel (sistema 1900) a `date`; vacío o cero, None."""
    if isinstance(valor, int | float) and valor > 0:
        return _ORIGEN_EXCEL + timedelta(days=int(valor))
    return None


def numero_como_texto(valor) -> str:
    """El SAT guarda unas claves como texto («01») y otras como número (1.0): las dos, a texto sin «.0»."""
    if isinstance(valor, float) and valor.is_integer():
        return str(int(valor))
    return str(valor).strip()


def leer_hoja(nombre: str, celdas: list[list]) -> Hoja:
    """Interpreta las celdas de una hoja (lista de filas) con la forma del catCFDI.

    Separado de xlrd para poder probarlo con hojas armadas a mano.
    """
    fila_version = None
    fila_encabezado = None
    for i, fila in enumerate(celdas):
        primera = str(fila[0]).strip() if fila else ""
        if fila_version is None and primera == "Versión CFDI":
            fila_version = i + 1
        elif primera.lower() == nombre.lower():
            fila_encabezado = i
            break
    if fila_version is None or fila_encabezado is None:
        raise ValueError(f"La hoja {nombre} no tiene la forma esperada del catCFDI (versión y encabezado).")
    version = celdas[fila_version]
    filas = tuple(tuple(fila) for fila in celdas[fila_encabezado + 1 :] if fila and numero_como_texto(fila[0]))
    return Hoja(
        nombre=nombre,
        version_catalogo=numero_como_texto(version[1]),
        revision_catalogo=numero_como_texto(version[2]),
        publicacion=fecha_excel(version[3]),
        encabezado=tuple(str(c).strip() for c in celdas[fila_encabezado]),
        filas=filas,
    )


def _libro(ruta):
    try:
        import xlrd
    except ImportError as error:  # pragma: no cover - depende del entorno
        raise ImportError("Leer el catCFDI necesita xlrd: uv run --with xlrd ...") from error
    return xlrd.open_workbook(str(ruta), on_demand=True)


def leer_libro(ruta, hojas: list[str]) -> dict[str, Hoja]:
    """Las hojas pedidas del .xls en `ruta`, ya interpretadas."""
    libro = _libro(ruta)
    try:
        resultado = {}
        for nombre in hojas:
            hoja = libro.sheet_by_name(nombre)
            celdas = [hoja.row_values(r) for r in range(hoja.nrows)]
            resultado[nombre] = leer_hoja(nombre, celdas)
            libro.unload_sheet(nombre)
        return resultado
    finally:
        libro.release_resources()


def claves_prod_serv(ruta) -> Iterator[tuple[str, str]]:
    """(clave, descripción) de todo `c_ClaveProdServ` vigente en el .xls de `ruta`, en el orden del SAT.

    Para el proyecto que necesite el catálogo completo en su base, p. ej. desde un comando propio:

        from djangom.sat.fuente import claves_prod_serv

        ClaveSAT.objects.bulk_create(
            (ClaveSAT(clave=c, descripcion=d) for c, d in claves_prod_serv(ruta)),
            batch_size=2000, ignore_conflicts=True,
        )

    Se omiten las claves con fecha de fin de vigencia.
    """
    hoja = leer_libro(ruta, [CLAVE_PROD_SERV_HOJA])[CLAVE_PROD_SERV_HOJA]
    for fila in hoja.vigentes():
        yield numero_como_texto(fila[0]).zfill(8), str(fila[1]).strip()
