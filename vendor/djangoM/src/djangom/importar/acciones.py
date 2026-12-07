"""Acciones de cada importación declarada con `permiso`: la vista previa y el aplicar de la pantalla de importar, para
que un agente suba el mismo Excel (docs/plataforma.md, «Contratos → acciones»).

Por importación (clave: `Importacion.accion` o el nombre de la clase sin «Importar», ImportarContactos →
«contactos»), sin código extra en el proyecto:

- importar.<clave>.previa (lee, `permiso`): valida sin tocar la base; conteos, errores por fila y columna y las
  primeras filas, las de error primero.
- importar.<clave>.aplicar (escribe, `permiso`): vuelve a validar y aplica todo o nada; con errores no aplica, salvo
  `saltar_errores` si la importación lo permite (`permitir_saltar_errores`).

El archivo llega en `contenido`, en base64, con el tope de IMPORTAR_MAX_BYTES (10 MB): un agente no tiene una sesión
donde dejar el archivo entre la previa y el aplicar, y una ruta del storage abriría lo que subió otra persona. La
vista web pasa los bytes ya leídos en `archivo`, fuera del esquema y de la bitácora. Las importaciones declaradas en
`importaciones.py` (o `importacion.py`) de una app se cargan al arrancar.
"""

import base64
import binascii
import hashlib
from typing import Any

from django.core.exceptions import ValidationError
from django.utils.module_loading import autodiscover_modules
from pydantic import Field, field_serializer, model_validator
from pydantic.json_schema import SkipJsonSchema

from djangom.acciones import Efecto, Entrada, accion
from djangom.conf import ajuste

from .importacion import DECLARADAS, ERROR, GENERAL, OMITIDA, ErrorAlAplicar, Importacion, ImportacionInvalida
from .lector import ErrorDeArchivo, leer_bytes

TOPE = 200


def _maximo() -> int:
    return ajuste("IMPORTAR_MAX_BYTES", 10 * 1024 * 1024)


class ArchivoIn(Entrada):
    nombre: str = Field("", max_length=200, description="Nombre del archivo, «clientes.xlsx»; solo informativo.")
    contenido: str = Field("", description="El .xlsx en base64, hasta IMPORTAR_MAX_BYTES (10 MB).")
    # Solo la vista web: los bytes ya leídos y la importación que armó su crear_importacion(). Fuera del esquema y de
    # la bitácora; un JSON no trae bytes ni una Importacion.
    archivo: SkipJsonSchema[Any] = Field(None, exclude=True)
    instancia: SkipJsonSchema[Any] = Field(None, exclude=True)

    @model_validator(mode="after")
    def _uno_solo(self):
        if self.archivo is not None:
            if self.contenido or not isinstance(self.archivo, bytes):
                raise ValueError("Manda el archivo en `contenido`, en base64.")
            return self
        if self.instancia is not None and not isinstance(self.instancia, Importacion):
            raise ValueError("`instancia` no es una importación.")
        if not self.contenido:
            raise ValueError("Falta `contenido` (base64).")
        # 4 caracteres por cada 3 bytes, más el relleno: se corta antes de decodificar algo enorme.
        if len(self.contenido) > _maximo() * 4 // 3 + 4:
            raise ValueError(f"El archivo pasa de {_maximo() // (1024 * 1024)} MB: divídelo en varios.")
        return self

    @field_serializer("contenido", when_used="json")
    def _huella(self, valor: str) -> str:
        return f"sha256:{hashlib.sha256(valor.encode()).hexdigest()}" if valor else ""


class AplicarIn(ArchivoIn):
    saltar_errores: bool = Field(False, description="Aplica las filas sin error y salta las demás, si se permite.")


def _bytes(datos: ArchivoIn) -> bytes:
    if datos.archivo is not None:
        return datos.archivo
    try:
        crudo = base64.b64decode(datos.contenido, validate=True)
    except (binascii.Error, ValueError):
        raise ValidationError({"contenido": "El contenido no es base64 válido."}) from None
    try:
        return leer_bytes(crudo)
    except ErrorDeArchivo as error:
        raise ValidationError({"contenido": str(error)}) from None


def _importacion(cls, usuario, datos: ArchivoIn):
    if datos.instancia is not None:
        if type(datos.instancia) is not cls:
            raise ValidationError("La importación no es de esta acción.")
        return datos.instancia
    return cls.para(usuario)


def resumen(resultado, limite: int = TOPE) -> dict:
    """Lo que pinta la vista previa: conteos, errores en texto y las filas que caben, las de error primero."""
    primero = [f for f in resultado.filas if f.estado in (ERROR, OMITIDA)][:limite]
    resto = [f for f in resultado.filas if f.estado not in (ERROR, OMITIDA)][: max(0, limite - len(primero))]
    filas = sorted(primero + resto, key=lambda f: f.numero)
    return {
        "nombre": resultado.nombre,
        "hoja": resultado.hoja,
        "valido": resultado.valido,
        "conteo": resultado.conteo,
        "resumen": resultado.resumen(),
        "errores": resultado.lista_de_errores()[:limite],
        "avisos": resultado.avisos,
        "ignorados": resultado.ignorados,
        "faltantes": [getattr(c, "nombre", str(c)) for c in resultado.faltantes],
        "filas": [
            {
                "numero": f.numero,
                "estado": f.estado,
                "celdas": f.celdas,
                "cambios": f.cambios,
                "avisos": f.avisos,
                "errores": {resultado.etiqueta(c) or GENERAL: m for c, m in f.errores.items()},
            }
            for f in filas
        ],  # fmt: skip
        "filas_total": len(resultado.filas),
    }


def _previa(cls, usuario, datos: ArchivoIn) -> dict:
    importacion = _importacion(cls, usuario, datos)
    return resumen(importacion.validar(_bytes(datos), nombre=datos.nombre))


def _aplicar(cls, usuario, datos: AplicarIn) -> dict:
    if datos.saltar_errores and not (cls.permitir_saltar_errores or datos.instancia is not None):
        raise ValidationError({"saltar_errores": "Esta importación no permite saltar las filas con error."})
    importacion = _importacion(cls, usuario, datos)
    resultado = importacion.validar(_bytes(datos), nombre=datos.nombre)
    try:
        conteo = importacion.aplicar(resultado, saltar_errores=datos.saltar_errores)
    except (ImportacionInvalida, ErrorAlAplicar) as error:
        error.resultado = resultado  # la vista vuelve a pintar la previa con lo que dijo esta validación
        raise
    return {"conteo": conteo, "saltadas": len(resultado.con_error) if datos.saltar_errores else 0}


def _registrar(cls, clave: str) -> bool:
    if not cls.permiso:
        return False
    verbos = [
        ("previa", _previa, Efecto.LEE, ArchivoIn, "",
         "Revisa el Excel sin tocar la base: cuántos nuevos, actualizados y con error, y el error de cada fila."),
        ("aplicar", _aplicar, Efecto.ESCRIBE, AplicarIn, "importar.aplicada",
         "Importa el Excel todo o nada: si una fila falla al guardar, no queda ninguna."),
    ]  # fmt: skip
    for verbo, funcion, efecto, entrada, evento, descripcion in verbos:

        def correr(usuario, datos, _funcion=funcion, _clave=clave):
            return _funcion(DECLARADAS.clase(_clave), usuario, datos)

        # La acción es de quien declaró la clase: la instantánea del catálogo solo toma lo de djangom.*, y las clases de
        # un proyecto (o de las pruebas) aparecen según qué se haya importado.
        correr.__module__ = cls.__module__

        correr.__doc__ = descripcion
        accion(f"importar.{clave}.{verbo}", permiso=cls.permiso, efecto=efecto, entrada=entrada, evento=evento,
               errores=(ImportacionInvalida, ErrorAlAplicar))(correr)  # fmt: skip
    return True


DECLARADAS.al_cargar(_registrar)
autodiscover_modules("importaciones")
autodiscover_modules("importacion")
