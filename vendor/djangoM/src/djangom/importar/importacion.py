"""La definición de una importación y sus dos pasos: validar (sin tocar la base) y aplicar (todo o nada).

    from djangom.importar import Importacion, columnas as col

    class ImportarArticulos(Importacion):
        modelo = Articulo
        llave = "clave"                      # con llave, una fila cuya clave ya existe actualiza en vez de duplicar
        columnas = [
            col.Texto("clave", "Clave", requerida=True),
            col.Texto("nombre", encabezados=["Descripción"], requerida=True),
            col.Decimal("precio"),
        ]

    importacion = ImportarArticulos()
    resultado = importacion.validar(archivo)           # vista previa: errores por fila y columna, conteos
    if resultado.valido:
        importacion.aplicar(resultado)                 # en una transacción: o entran todas o ninguna

Reglas que vienen de las rondas E2E de los importadores de cimejal (importar_empresas) y Creativo (importar_excel):

- Los encabezados se buscan en las primeras filas de la hoja (el export trae título arriba) y en la primera hoja que
  los tenga (trae «Resumen» antes); se comparan sin acentos, mayúsculas ni signos. Lo que no se reconoce se lista.
- Una celda vacía nunca borra lo que ya estaba capturado (cimejal n 15), salvo con `vacio_borra = True`.
- La llave se compara sin acentos ni mayúsculas («ABC-1» y «abc-1» son la misma, cimejal n 14). Si empata con dos
  registros, la fila es error y no se toca ninguno (cimejal r 7). Repetida en el archivo, la segunda es error.
- Una fila de totales al pie («Total», «Gran total») no es un registro: se omite con aviso (cimejal r 3).
- Validar no escribe ni bloquea nada (cimejal: la simulación dejaba candados); aplicar vuelve a buscar los registros,
  ahora con candado, y da los mismos conteos que la vista previa (cimejal t 11).
- `simular` corre la misma secuencia que aplicar, con el guardar() del proyecto, en una sola transacción que se deshace
  al final: da los conteos exactos de la corrida real, también lo que solo falla al guardar (cimejal 98079e5 t 11), y
  cada fila ve lo que cambiaron las anteriores (una renombra la clave X y la siguiente da de alta X). No bloquea los
  registros al buscarlos, pero los que actualiza quedan con el candado del UPDATE hasta que termina la simulación:
  quien quiera escribirlos espera ese rato.
- Los números de fila son los de Excel, como los ve el usuario.
- Una hoja de otro reporte del CRM (`otras_tablas`) se rechaza entera por sus encabezados, aunque traiga las columnas
  obligatorias: en otro reporte «Teléfono» o «Correo» pueden ser los de otra cosa y sobrescribirían datos (cimejal
  98079e5 y 51aadb4). Los años se ignoran al comparar: «Eventos 2025» y «Eventos 2026» son la misma columna.

Ajustes (`DJANGOM`): IMPORTAR_MAX_FILAS (5000 filas con datos), IMPORTAR_VACIAS_SEGUIDAS (1000: tras tantas filas
vacías seguidas se deja de leer). Los de tamaño, en `lector`.
"""

import copy
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from itertools import chain

from django.core.exceptions import FieldDoesNotExist, ImproperlyConfigured, ValidationError
from django.db import DatabaseError, models, transaction
from django.db.models import Q
from django.forms.forms import NON_FIELD_ERRORS

from djangom.conf import ajuste
from djangom.declaradas import Declaradas
from djangom.texto import CampoBusqueda, SinAcentos, normalizar

from .columnas import ErrorDeCelda, es_vacia, normalizar_encabezado, texto_de_celda
from .lector import CeldaInvalida, ErrorDeArchivo, LibroXlsx
from .validacion import Precarga

# Lo que normalizar quita y SinAcentos no: espacios de más, tabuladores, saltos y el espacio duro de Excel.
_ESPACIOS_RAROS = ("  ", "\t", "\n", "\r", "\xa0")

_ANIO = re.compile(r"\b(?:19|20)\d\d\b")

NUEVO, ACTUALIZADO, SIN_CAMBIOS, ERROR, OMITIDA = "nuevo", "actualizado", "sin_cambios", "error", "omitida"
GENERAL = "__all__"


class ErrorDeFila(Exception):
    """Lo lanza `revisar` o `guardar` del proyecto: la fila no se puede importar. El texto es para el usuario."""


class ImportacionInvalida(Exception):
    """Se pidió aplicar un resultado con errores sin el modo «saltar filas con error»."""


class ErrorAlAplicar(Exception):
    """Una fila falló al guardar: la transacción se deshizo entera y no quedó nada."""

    def __init__(self, numero: int, mensaje: str):
        self.numero, self.mensaje = numero, mensaje
        super().__init__(f"Fila {numero}: {mensaje} No se guardó nada.")


def clave_de_columna(texto) -> str:
    """El encabezado comparable entre exportaciones de años distintos: «Eventos 2025» → «eventos»."""
    return " ".join(_ANIO.sub(" ", normalizar_encabezado(texto)).split())


def _titulo_y_columnas(tabla) -> tuple[str, list]:
    """Una `djangom.exportar.Tabla` (sus columnas de Excel) o una pareja (título, [encabezados])."""
    if hasattr(tabla, "columnas_de"):
        return str(tabla.titulo), [c.titulo for c in tabla.columnas_de("excel")]
    titulo, columnas = tabla
    return str(titulo), list(columnas)


def mensajes_de(error) -> list[str]:
    if isinstance(error, ValidationError):
        return list(error.messages)
    return [str(error)]


@dataclass
class Fila:
    """Una fila de datos del archivo. `valores` son las celdas con dato ya convertidas (la fila limpia)."""

    numero: int
    celdas: dict[str, str] = field(default_factory=dict)
    valores: dict[str, object] = field(default_factory=dict)
    errores: dict[str, list[str]] = field(default_factory=dict)
    estado: str = NUEVO
    cambios: list[str] = field(default_factory=list)
    avisos: list[str] = field(default_factory=list)

    def error(self, campo: str, mensaje: str):
        """Anota el error (como oración: con mayúscula inicial) y deja la fila en ERROR."""
        mensaje = str(mensaje)
        self.errores.setdefault(campo, []).append(mensaje[:1].upper() + mensaje[1:])
        self.estado = ERROR

    @property
    def con_error(self) -> bool:
        return bool(self.errores)


@dataclass
class Resultado:
    """Lo que dijo la validación. `valido` = se puede aplicar sin saltar nada."""

    nombre: str = ""
    hoja: str = ""
    fila_encabezado: int = 0
    columnas: list = field(default_factory=list)
    faltantes: list = field(default_factory=list)
    ignorados: list[str] = field(default_factory=list)
    errores: list[str] = field(default_factory=list)
    avisos: list[str] = field(default_factory=list)
    filas: list[Fila] = field(default_factory=list)
    vacias: int = 0

    @property
    def conteo(self) -> dict[str, int]:
        estados = Counter(f.estado for f in self.filas)
        return {
            "nuevos": estados[NUEVO], "actualizados": estados[ACTUALIZADO], "sin_cambios": estados[SIN_CAMBIOS],
            "con_error": estados[ERROR], "omitidas": estados[OMITIDA], "vacias": self.vacias,
        }  # fmt: skip

    @property
    def con_error(self) -> list[Fila]:
        return [f for f in self.filas if f.con_error]

    @property
    def aplicables(self) -> list[Fila]:
        return [f for f in self.filas if f.estado in (NUEVO, ACTUALIZADO)]

    @property
    def valido(self) -> bool:
        return not self.errores and not self.con_error

    def etiqueta(self, campo: str) -> str:
        if campo == GENERAL:
            return ""
        return next((c.nombre for c in self.columnas if c.campo == campo), campo)

    def lista_de_errores(self) -> list[str]:
        """«Fila 7, Precio: «abc» no es una cantidad.», en orden de fila."""
        lineas = list(self.errores)
        for fila in self.con_error:
            for campo, mensajes in fila.errores.items():
                donde = f"Fila {fila.numero}" + (f", {self.etiqueta(campo)}" if campo != GENERAL else "")
                lineas.extend(f"{donde}: {m}" for m in mensajes)
        return lineas

    def resumen(self) -> str:
        c = self.conteo
        texto = f"{c['nuevos']} nuevos · {c['actualizados']} actualizados · {c['sin_cambios']} sin cambios · {c['con_error']} con error"
        if c["omitidas"]:
            texto += f" · {c['omitidas']} omitidas"
        if c["vacias"]:
            texto += f" · {c['vacias']} filas vacías"
        return texto


# Las importaciones con `permiso` ganan importar.<clave>.previa e importar.<clave>.aplicar (acciones.py).
DECLARADAS = Declaradas("Importar", "importar")


class Importacion:
    """Definición declarativa de una importación. Ver el docstring del módulo.

    Con `permiso` («contactos.administrar») y djangom.acciones instalada, gana las acciones importar.<clave>.previa y
    importar.<clave>.aplicar (clave: `accion`, o el nombre de la clase sin «Importar», en minúsculas con _), y la
    vista confirma por el ejecutor. `para(usuario)` la crea para quien importa: pasa `usuario=` si `__init__` lo pide.

    Atributos: `modelo` (opcional), `columnas`, `llave` (campo de una columna), `hoja` (nombre; si no, la primera con
    los encabezados), `titulo` (lo que se espera, «Directorio de clientes», para el mensaje de una hoja ajena),
    `filas_de_total`, `vacio_borra`, `validar_modelo` (full_clean del modelo en la vista previa y al
    guardar), `excluir_de_validacion` (campos que full_clean no revisa), `max_filas`.

    Puntos para el proyecto: `revisar(fila, existente)` (reglas entre columnas: lanza ErrorDeFila o ValidationError),
    `guardar(fila, existente)` (sin modelo es obligatorio), `cambios(fila, existente)`, `buscar_existentes(claves)` y
    `clave(valor)`.
    """

    modelo = None
    columnas: list = []
    llave: str | None = None
    hoja: str | None = None
    titulo = ""
    filas_de_total = frozenset({"total", "totales", "total general", "gran total", "suma", "subtotal"})
    vacio_borra = False
    validar_modelo = True
    excluir_de_validacion: tuple = ()
    max_filas: int | None = None
    filas_para_encabezado = 20
    permiso = ""  # «modulo.nivel» de djangom.permisos: sin él no hay acciones
    accion: str | None = ""
    permitir_saltar_errores = False  # para las acciones: la vista lo decide con su propio atributo
    simulando = False  # True mientras corre simular(): un guardar() con efectos fuera de la base (correo) los salta

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        DECLARADAS.anotar(cls)

    @classmethod
    def para(cls, usuario):
        import inspect

        if "usuario" in inspect.signature(cls.__init__).parameters:
            return cls(usuario=usuario)
        return cls()

    def __init__(self):
        # Copias: con_campo() completa cada columna con su campo del modelo sin tocar la definición de la clase.
        self.columnas = [copy.copy(c) for c in type(self).columnas]
        self._por_nombre = {}
        for columna in self.columnas:
            if self.modelo is not None:
                try:
                    columna.con_campo(self.modelo._meta.get_field(columna.campo))
                except FieldDoesNotExist:
                    pass
            if columna.campo == self.llave:
                columna.requerida = True
            for nombre in columna.nombres():
                otra = self._por_nombre.setdefault(nombre, columna)
                if otra is not columna:
                    raise ImproperlyConfigured(
                        f"{type(self).__name__}: el encabezado «{nombre}» es de {otra.campo} y de {columna.campo}."
                    )
        if self.llave and not any(c.campo == self.llave for c in self.columnas):
            raise ImproperlyConfigured(f"{type(self).__name__}: la llave «{self.llave}» no es una de las columnas.")

    # --- Puntos para el proyecto -------------------------------------------------------------------------------

    def clave(self, valor):
        """Cómo se comparan las llaves: el texto sin acentos, mayúsculas ni espacios de más."""
        if valor is None:
            return None
        return normalizar(valor) if isinstance(valor, str) else valor

    def buscar_existentes(self, claves: set, *, bloquear: bool = False) -> dict:
        """{clave: [registros]} de los que ya existen. Con `bloquear`, con select_for_update (solo al aplicar)."""
        if self.modelo is None or not self.llave or not claves:
            return {}
        gestor = self.modelo._default_manager
        pks = defaultdict(list)
        for pk, valor in self._candidatos(gestor, claves).values_list("pk", self.llave).iterator():
            k = self.clave(valor)
            if k in claves:
                pks[k].append(pk)
        consulta = gestor.filter(pk__in=[pk for lista in pks.values() for pk in lista])
        if bloquear:
            consulta = consulta.select_for_update()
        objetos = {o.pk: o for o in consulta}
        return {k: [objetos[pk] for pk in lista if pk in objetos] for k, lista in pks.items()}

    def _candidatos(self, gestor, claves: set):
        """Los registros que pueden empatar con `claves`, filtrados en la base; buscar_existentes confirma con clave().

        Banco de carga 2026-10-31: antes se recorría la tabla entera y se normalizaba cada llave en Python (20 mil
        contactos en cada validar y en cada aplicar). La base compara la llave sin acentos ni mayúsculas (SinAcentos,
        o el CampoBusqueda del modelo si es justo de la llave) y suma las filas con espacios raros, que normalizar
        junta y SinAcentos no. Con una clave() propia del proyecto no se sabe qué compara: se revisa todo, como antes.
        shortcut: letras con marca fuera de Latin-1 («ă», «ș») o formas de compatibilidad («ﬁ») guardadas en la base
        no empatan; si un cliente las usa en sus llaves, normalizarlas al guardar o redefinir clave().
        """
        if type(self).clave is not Importacion.clave:
            return gestor.all()
        campo = self.modelo._meta.get_field(self.llave)
        textos = [k for k in claves if isinstance(k, str)]
        if not isinstance(campo, models.CharField | models.TextField):
            return gestor.filter(**{f"{self.llave}__in": [k for k in claves if not isinstance(k, str)]})
        busqueda = next(
            (
                f.name
                for f in self.modelo._meta.concrete_fields
                if isinstance(f, CampoBusqueda) and f.expression == SinAcentos(self.llave)
            ),
            None,
        )
        if busqueda is None:
            gestor, busqueda = gestor.alias(_djangom_llave=SinAcentos(self.llave)), "_djangom_llave"
        condicion = Q(**{f"{busqueda}__in": textos})
        condicion |= Q(**{f"{self.llave}__startswith": " "}) | Q(**{f"{self.llave}__endswith": " "})
        for raro in _ESPACIOS_RAROS:
            condicion |= Q(**{f"{self.llave}__contains": raro})
        return gestor.filter(condicion)

    def _precargable(self) -> bool:
        return self.modelo is not None and self.validar_modelo

    def otras_tablas(self):
        """Las tablas de los otros reportes del CRM, para rechazar una hoja suya: `djangom.exportar.Tabla` o parejas
        (título, [encabezados]). Conviene sacarlas de los reportes mismos, así siguen al día si cambian (cimejal
        51aadb4). Si todas las columnas de una vienen en el encabezado y no son todas también de esta importación, la
        hoja es de ese reporte."""
        return ()

    def revisar(self, fila: dict, existente) -> None:
        """Reglas que miran varias columnas a la vez. Lanza ErrorDeFila o ValidationError (con dict, por columna)."""

    def _campos_del_modelo(self, fila: dict) -> dict:
        nombres = {f.name for f in self.modelo._meta.concrete_fields} | {
            f.attname for f in self.modelo._meta.concrete_fields
        }
        return {campo: valor for campo, valor in fila.items() if campo in nombres}

    def _vacio(self, campo: str):
        """El valor «vacío» de un campo del modelo, para vacio_borra: "" en texto, None si acepta nulo."""
        try:
            campo_modelo = self.modelo._meta.get_field(campo)
        except FieldDoesNotExist:
            return None
        if campo_modelo.null:
            return None
        return "" if isinstance(campo_modelo, models.CharField | models.TextField) else campo_modelo.get_default()

    def cambios(self, fila: dict, existente) -> list[str]:
        """Los campos que la fila cambia en `existente`. La llave no: empató sin acentos ni mayúsculas, y la escritura
        del archivo no reemplaza la capturada (cimejal n 15)."""
        if self.modelo is None:
            raise ImproperlyConfigured(f"{type(self).__name__}: sin modelo, define cambios(fila, existente).")
        return [c for c, v in self._campos_del_modelo(fila).items() if c != self.llave and getattr(existente, c) != v]

    def instancia(self, fila: dict, existente):
        """El registro como quedaría (sin guardar): nuevo con los valores de la fila, o una copia del existente."""
        if existente is None:
            return self.modelo(**self._campos_del_modelo(fila))
        objeto = copy.copy(existente)
        for campo in self.cambios(fila, existente):
            setattr(objeto, campo, fila[campo])
        return objeto

    def guardar(self, fila: dict, existente):
        """Crea o actualiza el registro y lo devuelve. Con un modelo, full_clean() y save(); el proyecto lo reemplaza."""
        if self.modelo is None:
            raise ImproperlyConfigured(f"{type(self).__name__}: sin modelo, define guardar(fila, existente).")
        objeto = existente if existente is not None else self.modelo(**self._campos_del_modelo(fila))
        if existente is not None:
            for campo in self.cambios(fila, existente):
                setattr(objeto, campo, fila[campo])
        if self.validar_modelo:
            precarga = getattr(self, "_precarga", None)
            if precarga is not None:
                precarga.full_clean(objeto, self.excluir_de_validacion)
            else:
                objeto.full_clean(exclude=list(self.excluir_de_validacion))
        objeto.save()
        if getattr(self, "_precarga", None) is not None:
            self._precarga.anotar(objeto)
        return objeto

    # --- Validar ------------------------------------------------------------------------------------------------

    def _mapear(self, celdas) -> dict[int, object]:
        mapa = {}
        for i, celda in enumerate(celdas or ()):
            columna = self._por_nombre.get(normalizar_encabezado(celda))
            if columna is not None and columna not in mapa.values():
                mapa[i] = columna
        return mapa

    def _requeridas(self) -> list:
        return [c for c in self.columnas if c.requerida]

    def _encabezado(self, libro: LibroXlsx):
        """(hoja, número de fila, mapa, filas que siguen) del encabezado: la primera fila que trae todas las columnas
        requeridas, en la hoja pedida o en la primera que las tenga. Si ninguna, la que más columnas reconoce."""
        hojas = [libro.hoja(self.hoja)] if self.hoja else libro.hojas
        mejor = None
        for nombre in hojas:
            filas = libro.filas(nombre)
            primeras = []
            for numero, celdas in filas:
                primeras.append((numero, celdas))
                if len(primeras) >= self.filas_para_encabezado:
                    break
            for i, (numero, celdas) in enumerate(primeras):
                mapa = self._mapear(celdas)
                if not mapa:
                    continue
                encontrado = (nombre, numero, celdas, mapa, (primeras[i + 1 :], filas))
                if all(c in mapa.values() for c in self._requeridas()):
                    return encontrado
                if mejor is None or len(mapa) > len(mejor[3]):
                    mejor = encontrado
        return mejor

    def validar(self, archivo, nombre: str = "") -> Resultado:
        """Lee y revisa el archivo sin escribir ni bloquear nada. Un problema del archivo va en `resultado.errores`."""
        resultado = Resultado(nombre=nombre or str(getattr(archivo, "name", "") or ""))
        try:
            with LibroXlsx(archivo) as libro:
                self._leer(libro, resultado)
        except ErrorDeArchivo as error:
            resultado.errores.append(str(error))
            resultado.filas = []
            return resultado
        if not resultado.errores:
            self._revisar_filas(resultado)
        return resultado

    def _ajenas(self) -> list[tuple[str, set[str]]]:
        propias = {clave_de_columna(n) for n in self._por_nombre}
        ajenas = []
        for tabla in self.otras_tablas():
            titulo, columnas = _titulo_y_columnas(tabla)
            claves = {clave_de_columna(c) for c in columnas} - {""}
            if claves and not claves <= propias:
                ajenas.append((titulo, claves))
        return ajenas

    def _rechazar_ajena(self, libro: LibroXlsx, encontrado):
        """ErrorDeArchivo si el encabezado (o, sin encabezado reconocido, alguna de las primeras filas) es el de una
        tabla de otro reporte del CRM."""
        ajenas = self._ajenas()
        if not ajenas:
            return
        if encontrado is not None:
            candidatas = [(encontrado[0], encontrado[2])]
        else:
            candidatas = []
            for nombre in [libro.hoja(self.hoja)] if self.hoja else libro.hojas:
                for i, (_, celdas) in enumerate(libro.filas(nombre)):
                    if i >= self.filas_para_encabezado:
                        break
                    candidatas.append((nombre, celdas))
        for hoja, celdas in candidatas:
            trae = {clave_de_columna(c) for c in celdas or ()} - {""}
            titulo = next((t for t, claves in ajenas if claves <= trae), "")
            if not titulo:
                continue
            if self.titulo:
                esperado = f"los de «{self.titulo}»"
            else:
                esperado = "columnas como " + ", ".join(f"«{c.nombre}»" for c in (self._requeridas() or self.columnas))
            raise ErrorDeArchivo(
                f"La hoja «{hoja}» trae los encabezados de «{titulo}», otro reporte del CRM; se esperaban {esperado}. "
                "Sus columnas no son las de esta importación y sobrescribirían datos."
            )

    def _leer(self, libro: LibroXlsx, resultado: Resultado):
        encontrado = self._encabezado(libro)
        self._rechazar_ajena(libro, encontrado)
        if encontrado is None:
            esperadas = ", ".join(f"«{c.nombre}»" for c in (self._requeridas() or self.columnas))
            donde = f"en la hoja «{self.hoja}»" if self.hoja else "en ninguna hoja"
            raise ErrorDeArchivo(f"No encontré la fila de encabezados {donde}. Se esperan columnas como {esperadas}.")
        resultado.hoja, resultado.fila_encabezado, encabezados, mapa, (primeras, resto) = encontrado
        resultado.columnas = list(mapa.values())
        resultado.faltantes = [c for c in self._requeridas() if c not in mapa.values()]
        for falta in resultado.faltantes:
            resultado.errores.append(f"Falta la columna «{falta.nombre}» (es obligatoria).")
        self._ignorados(encabezados, mapa, resultado)
        if resultado.errores:
            return
        maximo = self.max_filas or ajuste("IMPORTAR_MAX_FILAS", 5000)
        seguidas_max = ajuste("IMPORTAR_VACIAS_SEGUIDAS", 1000)
        vacias = 0
        llave = self.llave
        for numero, celdas in chain(primeras, resto):
            crudas = {col.campo: (celdas[i] if i < len(celdas) else None) for i, col in mapa.items()}
            if all(es_vacia(v) for v in crudas.values()):
                vacias += 1
                if vacias > seguidas_max:
                    break
                continue
            resultado.vacias += vacias
            vacias = 0
            if len(resultado.filas) >= maximo:
                resultado.errores.append(
                    f"El archivo trae más de {maximo:,} filas con datos: divídelo en varios y súbelos por separado."
                )
                resultado.filas = []
                return
            fila = Fila(numero=numero, celdas={campo: texto_de_celda(v) for campo, v in crudas.items()})
            resultado.filas.append(fila)
            if total := self._total(crudas, mapa, llave):
                fila.estado = OMITIDA
                fila.avisos.append(f"«{total}» es una fila de totales, no un registro: no se importó.")
                continue
            for campo, crudo in crudas.items():
                columna = next(c for c in mapa.values() if c.campo == campo)
                try:
                    valor = columna.limpiar(crudo)
                except ErrorDeCelda as error:
                    fila.error(campo, str(error))
                    continue
                if valor is None:
                    if columna.requerida:
                        fila.error(campo, "Está vacía y es obligatoria.")
                    elif self.vacio_borra and self.modelo is not None:
                        fila.valores[campo] = self._vacio(campo)
                    continue
                fila.valores[campo] = valor

    def _ignorados(self, encabezados, mapa: dict, resultado: Resultado):
        """Los encabezados que no son de ninguna columna (para que el usuario vea qué no se leyó) y los repetidos."""
        for i, celda in enumerate(encabezados):
            texto = texto_de_celda(celda)
            if not texto or isinstance(celda, CeldaInvalida) or i in mapa:
                continue
            if self._por_nombre.get(normalizar_encabezado(celda)) is not None:
                resultado.avisos.append(f"La columna «{texto}» viene dos veces: se usa la primera.")
            elif texto not in resultado.ignorados:
                resultado.ignorados.append(texto)

    def _total(self, crudas: dict, mapa: dict, llave: str | None) -> str:
        """El texto de una fila de totales: su primera celda con dato dice «Total» y no trae una llave aparte."""
        if not self.filas_de_total:
            return ""
        for columna in mapa.values():
            texto = texto_de_celda(crudas[columna.campo])
            if texto:
                if normalizar_encabezado(texto) not in self.filas_de_total:
                    return ""
                otra_llave = llave and columna.campo != llave and texto_de_celda(crudas.get(llave))
                return "" if otra_llave else texto
        return ""

    def _revisar_filas(self, resultado: Resultado):
        """Llave repetida o ambigua, cambios contra lo que ya existe, reglas del proyecto y del modelo."""
        llave = self.llave
        vistas: dict = {}
        if llave:
            for fila in resultado.filas:
                if fila.estado == OMITIDA or llave not in fila.valores:
                    continue
                k = self.clave(fila.valores[llave])
                if k in vistas:
                    fila.error(llave, f"«{fila.celdas[llave]}» ya viene en la fila {vistas[k]}: deja una sola.")
                else:
                    vistas[k] = fila.numero
        existentes = self.buscar_existentes(set(vistas), bloquear=False) if llave else {}
        por_validar = []
        for fila in resultado.filas:
            if fila.estado in (OMITIDA, ERROR):
                continue
            try:
                existente = self._unico(existentes, fila)
                self.revisar(fila.valores, existente)
                if existente is not None:
                    fila.cambios = list(self.cambios(fila.valores, existente))
                    fila.estado = ACTUALIZADO if fila.cambios else SIN_CAMBIOS
                if self._precargable() and fila.estado != SIN_CAMBIOS:
                    por_validar.append((fila, self.instancia(fila.valores, existente)))
            except ValidationError as error:
                self._errores_de_validacion(fila, error)
            except ErrorDeFila as error:
                fila.error(GENERAL, str(error))
        # full_clean al final y en lote (validacion.Precarga): los únicos y las foráneas, una consulta por campo.
        precarga = Precarga(self.modelo, [o for _, o in por_validar], self.excluir_de_validacion)
        for fila, objeto in por_validar:
            try:
                precarga.full_clean(objeto, self.excluir_de_validacion)
            except ValidationError as error:
                self._errores_de_validacion(fila, error)

    def _unico(self, existentes: dict, fila: Fila):
        if not self.llave:
            return None
        encontrados = existentes.get(self.clave(fila.valores.get(self.llave)), [])
        if len(encontrados) > 1:
            cuales = " y ".join(f"«{o}»" for o in encontrados[:3])
            raise ErrorDeFila(
                f"«{fila.celdas.get(self.llave)}» empata con {len(encontrados)} registros ({cuales}): no se tocó ninguno."
            )
        return encontrados[0] if encontrados else None

    def _errores_de_validacion(self, fila: Fila, error: ValidationError):
        if not hasattr(error, "error_dict"):
            for mensaje in error.messages:
                fila.error(GENERAL, mensaje)
            return
        campos = {c.campo for c in self.columnas}
        for campo, errores in error.message_dict.items():
            for mensaje in errores:
                if campo in campos and campo in fila.celdas:
                    fila.error(campo, mensaje)
                elif campo == NON_FIELD_ERRORS:
                    fila.error(GENERAL, mensaje)
                else:
                    etiqueta = self._etiqueta_de_campo(campo)
                    fila.error(GENERAL, f"{etiqueta}: {mensaje}")

    def _etiqueta_de_campo(self, campo: str) -> str:
        columna = next((c for c in self.columnas if c.campo == campo), None)
        if columna is not None:
            return columna.nombre
        try:
            nombre = str(self.modelo._meta.get_field(campo).verbose_name)
            return nombre[:1].upper() + nombre[1:]
        except (FieldDoesNotExist, AttributeError):
            return campo

    # --- Aplicar ------------------------------------------------------------------------------------------------

    def aplicar(self, resultado: Resultado, *, saltar_errores: bool = False) -> dict[str, int]:
        """Guarda las filas válidas en una sola transacción: si una falla, no queda ninguna (ErrorAlAplicar).

        Sin `saltar_errores`, solo corre si la validación pasó. Devuelve los conteos de lo que se guardó.
        """
        return self._correr(resultado, saltar_errores, simular=False)

    def simular(self, resultado: Resultado, *, saltar_errores: bool = False) -> dict[str, int]:
        """Lo mismo que aplicar (conteos, ImportacionInvalida, ErrorAlAplicar) sin dejar nada: todo se deshace.

        Lo que el guardar() del proyecto haga fuera de la base no se deshace: que mire `self.simulando`.
        """
        return self._correr(resultado, saltar_errores, simular=True)

    def _correr(self, resultado: Resultado, saltar_errores: bool, *, simular: bool) -> dict[str, int]:
        if resultado.errores:
            raise ImportacionInvalida(resultado.errores[0])
        if resultado.con_error and not saltar_errores:
            n = len(resultado.con_error)
            raise ImportacionInvalida(
                f"{n} {'fila tiene' if n == 1 else 'filas tienen'} errores: corrígelas o elige saltar las filas con error."
            )
        conteo = {"nuevos": 0, "actualizados": 0, "sin_cambios": 0}
        filas = [f for f in resultado.filas if f.estado in (NUEVO, ACTUALIZADO, SIN_CAMBIOS)]
        with transaction.atomic():
            claves = {self.clave(f.valores.get(self.llave)) for f in filas} if self.llave else set()
            existentes = self.buscar_existentes(claves, bloquear=not simular) if self.llave else {}
            self._precarga = self._precarga_al_aplicar(filas, existentes)
            self.simulando = simular
            try:
                conteo = self._aplicar_filas(filas, existentes, conteo)
            finally:
                self._precarga = None
                self.simulando = False
            if simular:
                transaction.set_rollback(True)
            return conteo

    def _precarga_al_aplicar(self, filas: list[Fila], existentes: dict):
        """La precarga de full_clean para el guardar() de la clase, ya con los registros bloqueados."""
        if not self._precargable() or type(self).guardar is not Importacion.guardar:
            return None
        objetos = []
        for fila in filas:
            try:
                existente = self._unico(existentes, fila)
            except ErrorDeFila:
                continue
            if existente is None or self.cambios(fila.valores, existente):
                objetos.append(self.instancia(fila.valores, existente))
        return Precarga(self.modelo, objetos, self.excluir_de_validacion) if objetos else None

    def _aplicar_filas(self, filas: list[Fila], existentes: dict, conteo: dict) -> dict[str, int]:
        for fila in filas:
            try:
                existente = self._unico(existentes, fila)
                if existente is not None and not self.cambios(fila.valores, existente):
                    conteo["sin_cambios"] += 1
                    continue
                self.revisar(fila.valores, existente)
                objeto = self.guardar(fila.valores, existente)
            except (ValidationError, ErrorDeFila, DatabaseError) as error:
                raise ErrorAlAplicar(fila.numero, self._texto_de_error(error)) from error
            conteo["actualizados" if existente is not None else "nuevos"] += 1
            if self.llave and existente is None:
                existentes[self.clave(fila.valores.get(self.llave))] = [objeto]
        return conteo

    def _texto_de_error(self, error) -> str:
        if isinstance(error, ValidationError) and hasattr(error, "error_dict"):
            return " ".join(
                f"{self._etiqueta_de_campo(c)}: {' '.join(m)}" if c != NON_FIELD_ERRORS else " ".join(m)
                for c, m in error.message_dict.items()
            )
        if isinstance(error, DatabaseError):
            return "la base de datos rechazó la fila (¿un valor repetido?)."
        return " ".join(mensajes_de(error))

    def importar(self, archivo, *, aplicar: bool = False, saltar_errores: bool = False):
        """Validar y, si se pide, aplicar. Devuelve (resultado, conteo aplicado o None)."""
        resultado = self.validar(archivo)
        if not aplicar:
            return resultado, None
        return resultado, self.aplicar(resultado, saltar_errores=saltar_errores)
