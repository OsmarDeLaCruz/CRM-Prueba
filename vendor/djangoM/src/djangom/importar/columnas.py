"""Columnas de una importación: qué encabezados acepta, cómo se convierte la celda y qué error ve el usuario.

    from djangom.importar import columnas as col

    col.Texto("nombre", "Nombre", encabezados=["Razón social"], requerida=True)
    col.Entero("cantidad", minimo=0)
    col.Decimal("precio", decimales=2)
    col.Fecha("alta", futura=False)
    col.Booleano("activo")
    col.Telefono("telefono")
    col.Opcion("tipo")                     # las opciones salen del campo del modelo (choices)

Cada columna convierte lo que trae openpyxl (texto, número, fecha, bool) a un valor de Python o lanza ErrorDeCelda con
un texto para el usuario. Una celda vacía es None: la importación decide si falta (requerida) o si no se toca.
También es vacía la que solo dice «N/A», «NA», «-» o «no aplica» (sin distinguir mayúsculas, acentos ni espacios): no
pisa lo capturado ni se lee como fecha o número (cimejal 0adaa12, 9821dc5).

Ajustes (`DJANGOM`): IMPORTAR_VACIOS (VACIOS: la lista de textos que cuentan como celda vacía).

Convenciones de México: la coma separa miles y el punto los decimales («$1,234.50»); las fechas escritas van día/mes/año.
De cimejal (`importar_empresas`: encabezados sin acentos, fechas en texto, sí/no, catálogo por etiqueta) y Creativo
(`importar_excel`: texto de celda, dinero, entero que cabe, varios teléfonos en una celda).
"""

import decimal as _decimal
import re
from datetime import date, datetime, time

from django.core.exceptions import ValidationError

from djangom.conf import ajuste
from djangom.fechas import MESES, MESES_CORTOS
from djangom.texto import normalizar, telefono_con_pais, telefono_de_mexico, telefono_legible, telefono_nacional

from .lector import CeldaInvalida

SI = {"si", "s", "x", "1", "true", "verdadero", "yes", "y", "✓", "✔"}
NO = {"no", "n", "0", "false", "falso"}
FORMATOS_FECHA = ("%d/%m/%Y", "%d-%m-%Y", "%d.%m.%Y", "%Y-%m-%d", "%Y/%m/%d", "%d/%m/%y", "%d-%m-%y")
# Una celda de teléfono con varios números («378 555 0100 / 33 1234 5678», «… y …»). De Creativo.
SEPARA_TELEFONOS = re.compile(r"\s*(?:[/,;|]|\by\b|\bo\b)\s*", re.IGNORECASE)
VACIOS = ("N/A", "NA", "-", "no aplica")
# Serial de fecha de Excel razonable: del 1 ene 1900 (1) al 31 dic 9999 (2958465).
SERIAL_MAXIMO = 2958465


class ErrorDeCelda(Exception):
    """El valor de una celda no sirve; el texto es lo que lee el usuario junto a la celda."""


def normalizar_encabezado(texto) -> str:
    """«Cumpleaños (contacto)» → «cumpleanos contacto»: sin acentos, mayúsculas, signos ni espacios de más (cimejal)."""
    return " ".join(re.sub(r"[^a-z0-9 ]+", " ", normalizar(texto_de_celda(texto))).split())


def _compacto(texto: str) -> str:
    return "".join(normalizar(texto).split())


def es_vacia(valor) -> bool:
    """None, solo espacios, o uno de IMPORTAR_VACIOS («N/A», «no aplica»…)."""
    if valor is None:
        return True
    if not isinstance(valor, str):
        return False
    compacto = _compacto(valor)
    return not compacto or compacto in {_compacto(v) for v in ajuste("IMPORTAR_VACIOS", VACIOS)}


def texto_de_celda(valor) -> str:
    """Una celda como se lee en la hoja: 47600.0 → «47600», fechas en dd/mm/aaaa, espacios simples (Creativo)."""
    if valor is None:
        return ""
    if isinstance(valor, CeldaInvalida):
        return valor.texto
    if isinstance(valor, bool):
        return "Sí" if valor else "No"
    if isinstance(valor, float) and valor.is_integer():
        valor = int(valor)
    if isinstance(valor, datetime):
        return (
            f"{valor:%d/%m/%Y %H:%M}" if (valor.hour, valor.minute, valor.second) != (0, 0, 0) else f"{valor:%d/%m/%Y}"
        )
    if isinstance(valor, date):
        return f"{valor:%d/%m/%Y}"
    return " ".join(str(valor).split())


class Columna:
    """Una columna esperada. `campo` es la llave en la fila limpia (y el campo del modelo, si hay modelo).

    - `etiqueta`: como se le nombra al usuario; por defecto el verbose_name del campo o el campo con espacios.
    - `encabezados`: otros nombres que acepta (se comparan sin acentos, mayúsculas ni signos).
    - `requerida`: la columna debe estar en el archivo y la celda no puede venir vacía.
    - `validar`: función extra sobre el valor ya convertido; lanza ValidationError o ErrorDeCelda.
    """

    tipo = "texto"

    def __init__(
        self,
        campo: str,
        etiqueta: str | None = None,
        *,
        encabezados=(),
        requerida: bool = False,
        validar=None,
        ayuda: str = "",
    ):
        self.campo = campo
        self.etiqueta = etiqueta
        self.encabezados = tuple(encabezados)
        self.requerida = requerida
        self.validar = validar
        self.ayuda = ayuda

    def __repr__(self) -> str:
        return f"{type(self).__name__}({self.campo!r})"

    @property
    def nombre(self) -> str:
        return self.etiqueta or self.campo.replace("_", " ").capitalize()

    def nombres(self) -> set[str]:
        """Los encabezados normalizados que reconoce."""
        todos = {self.campo.replace("_", " "), self.nombre, *self.encabezados}
        return {n for n in (normalizar_encabezado(t) for t in todos) if n}

    def con_campo(self, campo_modelo):
        """Completa lo que no se dijo con el campo del modelo (etiqueta, largo, decimales, opciones)."""
        if self.etiqueta is None and getattr(campo_modelo, "verbose_name", None):
            self.etiqueta = str(campo_modelo.verbose_name)[:1].upper() + str(campo_modelo.verbose_name)[1:]

    def limpiar(self, valor):
        """El valor de Python de la celda, None si viene vacía, o ErrorDeCelda."""
        if isinstance(valor, CeldaInvalida):
            if valor.motivo == "formula":
                raise ErrorDeCelda(
                    f"tiene una fórmula sin resultado guardado ({valor.texto[:40]}): ábrelo en Excel, guárdalo y "
                    "vuelve a subirlo, o pega solo los valores."
                )
            raise ErrorDeCelda(f"trae un error de Excel ({valor.texto}): corrige la fórmula o escribe el valor.")
        if es_vacia(valor):
            return None
        limpio = self.convertir(valor)
        if limpio is not None and self.validar is not None:
            try:
                resultado = self.validar(limpio)
            except ValidationError as error:
                raise ErrorDeCelda(" ".join(error.messages)) from None
            if resultado is not None:
                limpio = resultado
        return limpio

    def convertir(self, valor):
        raise NotImplementedError


class Texto(Columna):
    """Texto con espacios simples. `max_largo` sale del campo del modelo si no se da."""

    def __init__(self, campo, etiqueta=None, *, max_largo: int | None = None, **opciones):
        super().__init__(campo, etiqueta, **opciones)
        self.max_largo = max_largo

    def con_campo(self, campo_modelo):
        super().con_campo(campo_modelo)
        if self.max_largo is None:
            self.max_largo = getattr(campo_modelo, "max_length", None)

    def convertir(self, valor):
        texto = texto_de_celda(valor)
        if self.max_largo and len(texto) > self.max_largo:
            raise ErrorDeCelda(f"tiene {len(texto)} caracteres y caben {self.max_largo}.")
        return texto or None


def _numero_de_texto(texto: str) -> str:
    """«$ 1,234.50» → «1234.50»; «(12)» → «-12». La coma es de miles."""
    texto = texto.replace("$", "").replace(",", "").replace(" ", "").replace(" ", "")
    if texto.startswith("(") and texto.endswith(")"):
        texto = "-" + texto[1:-1]
    return texto


class Entero(Columna):
    """Número entero: 12, 12.0, «1,200» o «12.0»; 12.5 es error. Por defecto, lo que cabe en un IntegerField."""

    tipo = "entero"

    def __init__(
        self, campo, etiqueta=None, *, minimo: int | None = -2147483648, maximo: int | None = 2147483647, **opciones
    ):
        super().__init__(campo, etiqueta, **opciones)
        self.minimo, self.maximo = minimo, maximo

    def convertir(self, valor):
        if isinstance(valor, bool) or isinstance(valor, date | time):
            raise ErrorDeCelda(f"«{texto_de_celda(valor)}» no es un número entero.")
        try:
            numero = _decimal.Decimal(str(valor) if isinstance(valor, int | float) else _numero_de_texto(str(valor)))
        except _decimal.InvalidOperation:
            raise ErrorDeCelda(f"«{texto_de_celda(valor)}» no es un número entero.") from None
        if not numero.is_finite() or numero != numero.to_integral_value():
            raise ErrorDeCelda(f"«{texto_de_celda(valor)}» no es un número entero.")
        entero = int(numero)
        if self.minimo is not None and entero < self.minimo:
            raise ErrorDeCelda(f"{entero} es menor que {self.minimo}.")
        if self.maximo is not None and entero > self.maximo:
            raise ErrorDeCelda(f"{entero:,} es mayor que {self.maximo:,}.")
        return entero


class Decimal(Columna):
    """Cantidad con decimales: 1234.5, «$1,234.50». Con `decimales` (o los del campo), se redondea a ese número."""

    tipo = "decimal"

    def __init__(self, campo, etiqueta=None, *, decimales: int | None = None, minimo=None, maximo=None, **opciones):
        super().__init__(campo, etiqueta, **opciones)
        self.decimales, self.minimo, self.maximo = decimales, minimo, maximo
        self.digitos = None

    def con_campo(self, campo_modelo):
        super().con_campo(campo_modelo)
        if self.decimales is None:
            self.decimales = getattr(campo_modelo, "decimal_places", None)
        self.digitos = getattr(campo_modelo, "max_digits", None)

    def convertir(self, valor):
        if isinstance(valor, bool) or isinstance(valor, date | time):
            raise ErrorDeCelda(f"«{texto_de_celda(valor)}» no es una cantidad.")
        try:
            # repr del float: 0.1 es «0.1», no 0.1000000000000000055…
            numero = _decimal.Decimal(repr(valor) if isinstance(valor, float) else _numero_de_texto(str(valor)))
        except _decimal.InvalidOperation:
            raise ErrorDeCelda(f"«{texto_de_celda(valor)}» no es una cantidad.") from None
        if not numero.is_finite():
            raise ErrorDeCelda(f"«{texto_de_celda(valor)}» no es una cantidad.")
        if self.decimales is not None:
            numero = numero.quantize(_decimal.Decimal(1).scaleb(-self.decimales), rounding=_decimal.ROUND_HALF_UP)
        if self.digitos is not None and self.decimales is not None:
            enteros = self.digitos - self.decimales
            if abs(numero) >= _decimal.Decimal(10) ** enteros:
                raise ErrorDeCelda(f"{numero:,} no cabe: hasta {enteros} dígitos antes del punto.")
        if self.minimo is not None and numero < self.minimo:
            raise ErrorDeCelda(f"{numero:,} es menor que {self.minimo:,}.")
        if self.maximo is not None and numero > self.maximo:
            raise ErrorDeCelda(f"{numero:,} es mayor que {self.maximo:,}.")
        return numero


def _mes(nombre: str) -> int | None:
    nombre = nombre.rstrip(".")
    for i, (largo, corto) in enumerate(zip(MESES, MESES_CORTOS, strict=True), start=1):
        if nombre in (largo, corto) or (len(nombre) >= 3 and largo.startswith(nombre)):
            return i
    return {"set": 9, "sept": 9}.get(nombre)


def fecha_de_texto(texto: str) -> date | None:
    """«15/03/2001», «2001-03-15», «15 de marzo de 2001», «15-mar-2001» → date; None si no se reconoce."""
    texto = texto.strip()
    for formato in FORMATOS_FECHA:
        try:
            return datetime.strptime(texto, formato).date()
        except ValueError:
            pass
    # «2001-03-15 00:00:00» de un export que pasó la fecha a texto
    try:
        return datetime.fromisoformat(texto).date()
    except ValueError:
        pass
    partes = [p for p in re.split(r"[\s\-/.,]+", normalizar(texto)) if p and p != "de"]
    if len(partes) == 3 and partes[0].isdigit() and partes[2].isdigit() and (mes := _mes(partes[1])):
        anio = int(partes[2])
        anio += 2000 if len(partes[2]) == 2 and anio < 69 else 1900 if len(partes[2]) == 2 else 0
        try:
            return date(anio, mes, int(partes[0]))
        except ValueError:
            return None
    return None


class Fecha(Columna):
    """Fecha: la celda de fecha de Excel, el serial (45123) en una celda sin formato o el texto día/mes/año.

    `anio_min` (1900, como la app de cimejal: «1890» o «0026» tecleados son error) y `futura=False` (Creativo H112: una
    entrega en 2099 era un error de captura que sacaba al cliente de la agenda por años).
    """

    tipo = "fecha"

    def __init__(
        self,
        campo,
        etiqueta=None,
        *,
        anio_min: int = 1900,
        anio_max: int | None = None,
        futura: bool = True,
        **opciones,
    ):
        super().__init__(campo, etiqueta, **opciones)
        self.anio_min, self.anio_max, self.futura = anio_min, anio_max, futura

    def convertir(self, valor):
        if isinstance(valor, datetime):
            dia = valor.date()
        elif isinstance(valor, date):
            dia = valor
        elif isinstance(valor, bool) or isinstance(valor, time):
            raise ErrorDeCelda(f"«{texto_de_celda(valor)}» no es una fecha.")
        elif isinstance(valor, int | float):
            if not 1 <= valor <= SERIAL_MAXIMO:
                raise ErrorDeCelda(f"«{texto_de_celda(valor)}» no es una fecha.")
            from openpyxl.utils.datetime import from_excel

            dia = from_excel(valor).date()
        else:
            dia = fecha_de_texto(str(valor))
            if dia is None:
                raise ErrorDeCelda(f"no reconozco la fecha «{texto_de_celda(valor)}»: escríbela como dd/mm/aaaa.")
        if dia.year < self.anio_min or (self.anio_max and dia.year > self.anio_max):
            raise ErrorDeCelda(f"el año {dia.year} no es posible (vino «{texto_de_celda(valor)}»).")
        if not self.futura:
            from django.utils import timezone

            if dia > timezone.localdate():
                raise ErrorDeCelda(f"{dia:%d/%m/%Y} es futura: revisa el año.")
        return dia


class Booleano(Columna):
    """Sí o no: la casilla de Excel (VERDADERO/FALSO), «sí», «si», «x», «1», «no», «0»… Otra cosa es error."""

    tipo = "booleano"

    def convertir(self, valor):
        if isinstance(valor, bool):
            return valor
        marca = normalizar(texto_de_celda(valor)).rstrip(".")
        if marca in SI:
            return True
        if marca in NO:
            return False
        raise ErrorDeCelda(f"usa Sí o No (vino «{texto_de_celda(valor)}»).")


class Telefono(Columna):
    """Teléfono de México (o de otro país, si el proyecto lo permite) con las reglas de djangom.texto.

    `formato`: "con_pais" (la forma de guardar y comparar, 52 + 10 dígitos), "nacional" (10 dígitos), "legible"
    («+52 33 1234 5678») u "original" (como venía, ya validado). `varios`: qué hacer con una celda que trae más de un
    número; "error" (por defecto) o "primero" (Creativo: el primero es el principal).
    """

    tipo = "telefono"
    FORMATOS = ("con_pais", "nacional", "legible", "original")

    def __init__(self, campo, etiqueta=None, *, formato: str = "con_pais", varios: str = "error", **opciones):
        super().__init__(campo, etiqueta, **opciones)
        if formato not in self.FORMATOS:
            raise ValueError(f"formato debe ser uno de {self.FORMATOS}")
        if varios not in ("error", "primero"):
            raise ValueError("varios debe ser «error» o «primero»")
        self.formato, self.varios = formato, varios

    def convertir(self, valor):
        texto = texto_de_celda(valor)
        partes = [p for p in SEPARA_TELEFONOS.split(texto) if len(re.sub(r"\D", "", p)) >= 7]
        if len(partes) > 1:
            if self.varios == "error":
                raise ErrorDeCelda(f"trae {len(partes)} números («{texto}»): deja uno solo en la celda.")
            texto = partes[0]
        digitos = telefono_con_pais(texto)
        if not digitos:
            raise ErrorDeCelda(f"«{texto}» no es un teléfono válido: escribe los 10 dígitos, con la lada.")
        if self.formato == "nacional":
            return telefono_nacional(texto) if telefono_de_mexico(texto) else digitos
        if self.formato == "legible":
            return telefono_legible(texto)
        if self.formato == "original":
            return texto.strip()
        return digitos


class Opcion(Columna):
    """Un valor de catálogo escrito por su etiqueta legible o por su código, sin importar acentos ni mayúsculas.

    `opciones` es una lista de (código, etiqueta), como `choices`; si no se da, sale del campo del modelo. Si lo escrito
    no es una etiqueta completa, vale el principio de una sola etiqueta («alta» → «Alta prioridad»); si empata con
    varias, es error. Un valor desconocido nunca se vuelve otro (Creativo H114).
    """

    tipo = "opcion"

    def __init__(self, campo, etiqueta=None, *, opciones=None, **opciones_columna):
        super().__init__(campo, etiqueta, **opciones_columna)
        self.opciones = list(opciones) if opciones is not None else None

    def con_campo(self, campo_modelo):
        super().con_campo(campo_modelo)
        if self.opciones is None and getattr(campo_modelo, "choices", None):
            self.opciones = [(c, str(e)) for c, e in campo_modelo.flatchoices]

    def _legibles(self) -> str:
        return ", ".join(f"«{e}»" for _, e in self.opciones or ())

    def convertir(self, valor):
        texto = texto_de_celda(valor)
        buscado = normalizar_encabezado(texto)
        opciones = self.opciones or []
        for codigo, etiqueta in opciones:
            if buscado in (normalizar_encabezado(codigo), normalizar_encabezado(etiqueta)):
                return codigo
        parecidas = [
            codigo
            for codigo, etiqueta in opciones
            if buscado and (normalizar_encabezado(etiqueta) + " ").startswith(buscado + " ")
        ]
        if len(parecidas) == 1:
            return parecidas[0]
        raise ErrorDeCelda(f"«{texto}» no es una opción válida. Usa una de: {self._legibles()}.")
