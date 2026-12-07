"""Salida Excel (openpyxl): una hoja por tabla, con encabezado congelado, filtros, tipos reales de celda y totales.

Portado de cimejal (crm/reportes/excel.py) con lo de Creativo (nombres de hoja, N39) y gardenia (dinero, hora local).
Ningún texto se vuelve fórmula: toda celda se escribe por `_escribir` (cimejal H18 y H57).
"""

import re
from collections.abc import Sequence
from copy import copy
from datetime import date, datetime
from decimal import Decimal
from io import BytesIO

from djangom.conf import ajuste

from ._dependencias import openpyxl
from .tabla import Columna, Metadatos, Tabla, lista_de_tablas, normalizar, texto_normalizado
from .turno import turno

CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
FORMATO_FECHA = "dd/mm/yyyy"
FORMATO_FECHA_HORA = "dd/mm/yyyy hh:mm"
# Un texto que empieza así Excel lo puede leer como fórmula (inyección de fórmulas / CSV).
INICIO_FORMULA = ("=", "+", "-", "@", "\t", "\r")
# Filas arriba del encabezado: título, periodo, generado y la nota (o el aviso de tabla vacía), fuera de los datos.
FILA_ENCABEZADO = 5
ANCHO_MINIMO, ANCHO_MAXIMO = 8, 60
LARGO_HOJA = 31
HOJA_METADATOS = "Metadatos"
# Excel reserva «History» (la hoja del control de cambios): no abre un libro con una hoja así.
HOJAS_RESERVADAS = {"history"}
ALINEACION_EXCEL = {"izquierda": "left", "centro": "center", "derecha": "right"}
# Con más filas (entre todas las tablas), el libro va en modo de solo escritura: openpyxl no guarda cada celda.
SOLO_ESCRITURA_DESDE = 2000


def _colores() -> dict[str, str]:
    """Colores neutros; el proyecto los cambia con DJANGOM["EXPORTAR_EXCEL_COLORES"] (hex sin #)."""
    return {
        "encabezado": "374151",
        "encabezado_texto": "FFFFFF",
        "titulo": "111827",
        "tenue": "6B7280",
        "linea": "D1D5DB",
        "total": "F3F4F6",
        **ajuste("EXPORTAR_EXCEL_COLORES", {}),
    }


def nombre_hoja(titulo: str, usados: set[str]) -> str:
    """Nombre válido y único (sin distinguir mayúsculas): sin []:*?/\\, sin comilla al inicio o al final, máximo 31
    caracteres y nunca «History». openpyxl daba ValueError con esos caracteres y la descarga, 500 (Creativo N39)."""
    base = re.sub(r"[\[\]:*?/\\]+", "-", str(titulo)).strip().strip("'").strip()[:LARGO_HOJA].strip() or "Hoja"
    nombre, n = base, 2
    while nombre.lower() in usados or nombre.lower() in HOJAS_RESERVADAS:
        sufijo = f" ({n})"
        nombre = base[: LARGO_HOJA - len(sufijo)].rstrip().strip("'") + sufijo
        n += 1
    usados.add(nombre.lower())
    return nombre


def formato(columna: Columna, valor) -> str | None:
    """Formato de número de la celda según el tipo de la columna (el de una fecha, según el valor)."""
    if isinstance(valor, datetime):
        return FORMATO_FECHA_HORA
    if isinstance(valor, date):
        return FORMATO_FECHA
    if isinstance(valor, bool) or not isinstance(valor, (int, float, Decimal)):
        return None
    decimales = "." + "0" * columna.lugares if columna.lugares else ""
    if columna.tipo == "porcentaje":
        return f"0{decimales}%"
    if columna.tipo == "dinero":
        return f'"{ajuste("EXPORTAR_MONEDA", "$")}"#,##0{decimales}'
    if columna.tipo == "entero":
        return "#,##0"
    if columna.tipo == "decimal":
        return f"#,##0{decimales}"
    return None


class _Libro:
    """Un libro en construcción: estilos de openpyxl creados una vez y la única vía de escritura de celdas.

    Las hojas se escriben fila por fila con `ws.append` y anchos, congelado y página se fijan antes: así el mismo
    código sirve al libro normal y al de solo escritura (`solo_escritura`), que no guarda las celdas en memoria.
    """

    def __init__(self, metadatos: Metadatos | None, *, solo_escritura: bool = False):
        self.xl = openpyxl()
        from openpyxl.cell import Cell
        from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
        from openpyxl.utils import get_column_letter
        from openpyxl.worksheet.worksheet import Worksheet

        self.carta = Worksheet.PAPERSIZE_LETTER
        self.Cell, self.Alignment, self.Font, self.letra = Cell, Alignment, Font, get_column_letter
        colores = _colores()
        self.metadatos = metadatos
        self.libro = self.xl.Workbook(write_only=solo_escritura)
        if not solo_escritura:
            self.libro.remove(self.libro.active)
        self.usados: set[str] = set()
        self.fuente_titulo = Font(size=14, bold=True, color=colores["titulo"])
        self.fuente_info = Font(size=10, color=colores["tenue"])
        self.fuente_encabezado = Font(bold=True, color=colores["encabezado_texto"])
        self.fuente_total = Font(bold=True)
        self.relleno_encabezado = PatternFill(
            "solid", start_color=colores["encabezado"], end_color=colores["encabezado"]
        )
        self.relleno_total = PatternFill("solid", start_color=colores["total"], end_color=colores["total"])
        self.borde_total = Border(top=Side(style="thin", color=colores["linea"]))
        self.borde_celda = Border(bottom=Side(style="hair", color=colores["linea"]))

    def celda(self, ws, valor, *, formato: str | None = None, fuente=None):
        """Única vía de escritura: ninguna celda con texto se vuelve fórmula.

        Un texto que empieza con =, +, -, @ (o tabulador, retorno) se guarda como texto y con «prefijo de comilla»
        (quotePrefix): Excel no lo evalúa al abrir ni al editar la celda. El valor no cambia (cimejal H18, H57).
        """
        celda = self.Cell(ws, row=1, column=1)  # ws.append le pone su lugar; sin uno, openpyxl no la sabe nombrar
        celda.value = valor
        if isinstance(valor, str) and valor.startswith(INICIO_FORMULA):
            celda.data_type = "s"
            celda.quotePrefix = True
        if formato:
            celda.number_format = formato
        if fuente is not None:
            celda.font = fuente
        return celda

    def _fila(self, tabla: Tabla, fila, columnas, largos: list[int]) -> list:
        """Los valores de la fila ya normalizados, y su texto medido para el ancho: una vez por celda (no en una
        columna con `ancho` fijo, que no lo usa)."""
        valores = []
        for i, columna in enumerate(columnas):
            valor = normalizar(tabla.valor(fila, columna), columna)
            if not columna.ancho:
                largos[i] = max(largos[i], len(texto_normalizado(valor, columna)))
            valores.append(valor)
        return valores

    def hoja_tabla(self, tabla: Tabla, *, cabecera: bool):
        ws = self.libro.create_sheet(nombre_hoja(tabla.hoja or tabla.titulo, self.usados))
        columnas = tabla.columnas_de("excel")
        if not columnas:
            raise ValueError(f"La tabla {tabla.titulo!r} no tiene columnas para Excel")
        encabezado = FILA_ENCABEZADO if cabecera else 1
        letra = self.letra
        # Estilos y formatos de `_celdas`, por índice de columna: valen solo para esta hoja.
        self._estilos, self._formatos = {}, {}

        largos = [len(c.titulo) for c in columnas]
        filas = [self._fila(tabla, fila, columnas, largos) for fila in tabla.filas]
        totales = self._fila(tabla, tabla.totales, columnas, largos) if tabla.totales is not None else None

        # Lo de la hoja antes de la primera fila: el libro de solo escritura lo escribe al empezar.
        # Encabezado congelado; con más de 3 columnas también la primera, la que dice de quién es la fila.
        ws.freeze_panes = f"{'B' if len(columnas) > 3 else 'A'}{encabezado + 1}"
        for i, columna in enumerate(columnas, start=1):
            ancho = columna.ancho or max(ANCHO_MINIMO, min(largos[i - 1] + 2, ANCHO_MAXIMO))
            ws.column_dimensions[letra(i)].width = ancho
        if cabecera:
            ws.row_dimensions[1].height = 22
        ws.row_dimensions[encabezado].height = 20
        self.pagina(ws, encabezado)

        if cabecera:
            ws.append([self.celda(ws, tabla.titulo, fuente=self.fuente_titulo)])
            for linea in (tabla.texto_periodo, self.metadatos.texto if self.metadatos is not None else ""):
                ws.append([self.celda(ws, linea, fuente=self.fuente_info)] if linea else [])
            # Arriba de los encabezados, fuera del área de datos: el aviso de tabla vacía o la nota. Así el Excel se
            # puede volver a importar sin que el aviso parezca una fila (cimejal H53).
            aviso = " ".join(p for p in (tabla.aviso_de_corte, tabla.nota if tabla.filas else tabla.vacio) if p)
            ws.append([self.celda(ws, aviso, fuente=self.fuente_info)] if aviso else [])

        titulos = []
        for columna in columnas:
            celda = self.celda(ws, columna.titulo or None, fuente=self.fuente_encabezado)
            celda.fill = self.relleno_encabezado
            celda.alignment = self.Alignment(
                horizontal=ALINEACION_EXCEL[columna.alinear], vertical="center", wrap_text=True
            )
            titulos.append(celda)
        ws.append(titulos)

        alineaciones = {
            i: self.Alignment(
                horizontal=ALINEACION_EXCEL[c.alineacion] if c.alineacion else None,
                vertical="top" if c.envolver else None,
                wrap_text=c.envolver or None,
            )
            for i, c in enumerate(columnas)
            if c.alineacion or c.envolver
        }
        for valores in filas:
            ws.append(self._celdas(ws, columnas, valores, alineaciones, borde=self.borde_celda))
        ultima_dato = encabezado + len(filas)
        if totales is not None:
            celdas = self._celdas(ws, columnas, totales, alineaciones, borde=self.borde_total, fuente=self.fuente_total)
            for celda in celdas:
                celda.fill = self.relleno_total
            ws.append(celdas)

        # El filtro cubre el encabezado y los datos, no los totales (que si no se ordenarían con las filas).
        ws.auto_filter.ref = f"A{encabezado}:{letra(len(columnas))}{ultima_dato}"

    def _celdas(self, ws, columnas, valores, alineaciones, *, borde, fuente=None) -> list:
        """Las celdas de una fila de datos (o de totales) con su estilo.

        El estilo completo de cada combinación (columna, formato, comilla, borde, fuente) se arma una vez y las demás
        celdas copian su `StyleArray`: asignar borde, fuente y formato celda por celda hace que openpyxl calcule el hash
        de cada objeto de estilo para buscarlo en sus listas. Banco de carga, 2026-10-31: existencias de 4 mil
        productos de 775 a 575 ms y 30 mil ventas de 7.7 a 5.8 s (lo que queda es la escritura del XML de openpyxl);
        el archivo sale idéntico.
        """
        celdas = []
        estilos = self._estilos
        formatos = self._formatos
        for i, (columna, valor) in enumerate(zip(columnas, valores, strict=True)):
            # El formato depende solo de la columna y del tipo del valor.
            tipo = (i, valor.__class__)
            if tipo not in formatos:
                formatos[tipo] = formato(columna, valor)
            numero = formatos[tipo]
            comilla = isinstance(valor, str) and valor.startswith(INICIO_FORMULA)
            llave = (i, numero, comilla, id(borde), id(fuente))
            estilo = estilos.get(llave)
            if estilo is None:
                celda = self.celda(ws, valor, formato=numero, fuente=fuente)
                celda.border = borde
                if i in alineaciones:
                    celda.alignment = alineaciones[i]
                estilos[llave] = (copy(celda._style), borde, fuente)  # guarda borde y fuente: su id no se recicla
            else:
                celda = self.Cell(ws, row=1, column=1)
                celda.value = valor
                if comilla:
                    celda.data_type = "s"
                celda._style = copy(estilo[0])
            celdas.append(celda)
        return celdas

    def hoja_metadatos(self, tablas: list[Tabla]):
        datos = self.metadatos
        ws = self.libro.create_sheet(nombre_hoja(HOJA_METADATOS, self.usados))
        negrita = self.Font(bold=True)
        ws.column_dimensions["A"].width = max([14] + [len(k) + 2 for k, _ in datos.pares])
        ws.column_dimensions["B"].width = min(ANCHO_MAXIMO, max([18] + [len(v) + 2 for _, v in datos.pares]))
        filas = [
            ("Generado el", datos.cuando, FORMATO_FECHA_HORA),
            ("Generado por", datos.por or None, None),
        ]
        periodo = next((t.texto_periodo for t in tablas if t.texto_periodo), "")
        if periodo:
            filas.append(("Periodo", periodo, None))
        filas += [("Aviso", t.aviso_de_corte, None) for t in tablas if t.cortada]
        for etiqueta, valor, formato_valor in filas:
            ws.append([self.celda(ws, etiqueta, fuente=negrita), self.celda(ws, valor, formato=formato_valor)])
        if datos.pares:
            ws.append([])
            ws.append([self.celda(ws, "Filtros", fuente=negrita)])
            for clave, valor in datos.pares:
                ws.append([self.celda(ws, clave), self.celda(ws, valor)])

    def pagina(self, ws, encabezado: int):
        ws.page_setup.orientation = "landscape"
        ws.page_setup.paperSize = self.carta
        ws.page_setup.fitToWidth = 1
        ws.page_setup.fitToHeight = 0
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.print_title_rows = f"{encabezado}:{encabezado}"


def generar_excel(
    tablas: Tabla | Sequence[Tabla],
    *,
    metadatos: Metadatos | None = None,
    titulo: str = "",
    cabecera: bool = True,
) -> bytes:
    """Un libro con una hoja por tabla y, con `metadatos`, la hoja «Metadatos» al final.

    `cabecera=False` pone los encabezados en la fila 1 (sin título ni periodo arriba): un Excel para reimportar.
    """
    with turno():
        return _generar_excel(tablas, metadatos=metadatos, titulo=titulo, cabecera=cabecera)


def _generar_excel(tablas, *, metadatos, titulo, cabecera) -> bytes:
    lista = lista_de_tablas(tablas)
    filas = sum(len(t.filas) for t in lista)
    libro = _Libro(metadatos, solo_escritura=filas > ajuste("EXPORTAR_EXCEL_SOLO_ESCRITURA", SOLO_ESCRITURA_DESDE))
    for tabla in lista:
        libro.hoja_tabla(tabla, cabecera=cabecera)
    if metadatos is not None:
        libro.hoja_metadatos(lista)
    propiedades = libro.libro.properties
    propiedades.title = titulo or lista[0].titulo
    # openpyxl firma «openpyxl» como autor si nadie dice otra cosa.
    propiedades.creator = (metadatos.por if metadatos else "") or ajuste("EXPORTAR_AUTOR", "")
    salida = BytesIO()
    libro.libro.save(salida)
    return salida.getvalue()
