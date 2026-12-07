"""Campos secretos de una entrada (una contraseña, una llave de API): nunca llegan en claro a la bitácora.

    class CrearIn(Entrada):
        contrasena: Secreto = Field(min_length=1, max_length=128)

`Secreto` es un texto que en JSON sale como "***" y que el esquema marca `writeOnly` y `secreto`. El ejecutor enmascara
por nombre de campo, según el esquema de la acción, en toda ruta: la ejecución que sale bien, la negada, la fallida, la
simulada y la de una entrada que ni siquiera validó (ahí solo hay el diccionario crudo). Una Confirmacion guarda la
huella HMAC de los secretos, para que aprobar una llamada no ampare la misma llamada con otra contraseña.
"""

import hashlib
import hmac
import json
import types
import typing
from collections.abc import Mapping
from typing import Annotated

from django.conf import settings
from pydantic import BaseModel, Field, PlainSerializer

OCULTO = "***"


class _Marca:
    """Marca de `Secreto` en los metadatos del campo: así se reconoce sin depender del esquema JSON."""

    def __repr__(self):
        return "Secreto"


MARCA = _Marca()

Secreto = Annotated[
    str,
    MARCA,
    Field(json_schema_extra={"secreto": True, "writeOnly": True}),
    PlainSerializer(lambda _valor: OCULTO, return_type=str, when_used="json"),
]


class _Cada:
    """Nodo del árbol para los valores de un diccionario (`dict[str, Sub]`, `dict[str, Secreto]`): la regla de adentro
    se aplica a cada valor, sin importar la llave, que pone quien llama."""

    __slots__ = ("regla",)

    def __init__(self, regla):
        self.regla = regla

    def __eq__(self, otro):
        return isinstance(otro, _Cada) and otro.regla == self.regla

    def __repr__(self):
        return f"_Cada({self.regla!r})"


def _unir(a, b):
    """Dos reglas de la misma posición (las ramas de una unión): un secreto gana; dos árboles se juntan."""
    if a is None:
        return b
    if b is None or a == b:
        return a
    if a is True or b is True:
        return True
    if isinstance(a, _Cada) and isinstance(b, _Cada):
        return _Cada(_unir(a.regla, b.regla))
    if isinstance(a, dict) and isinstance(b, dict):
        salida = dict(a)
        for llave, regla in b.items():
            salida[llave] = _unir(salida.get(llave), regla)
        return salida
    return a if isinstance(a, dict) else b  # shortcut: un árbol y un _Cada en la misma unión; no hay ninguno hoy


def _regla(anotacion, vistos: frozenset):
    """La regla de una anotación: True (secreto), {campo: regla} (modelo), _Cada (valores de un dict) o None. Una
    lista o tupla es transparente: `_tapar` y `_extraer` la recorren."""
    if typing.get_origin(anotacion) is Annotated:
        base, *metadatos = typing.get_args(anotacion)
        if any(m is MARCA for m in metadatos):
            return True
        return _regla(base, vistos)
    if isinstance(anotacion, type) and issubclass(anotacion, BaseModel):
        return campos(anotacion, vistos) or None
    origen = typing.get_origin(anotacion)
    if origen is None and not isinstance(anotacion, types.UnionType):
        return None
    argumentos = typing.get_args(anotacion)
    if isinstance(origen, type) and issubclass(origen, Mapping):
        interna = _regla(argumentos[-1], vistos) if argumentos else None
        return None if interna is None else _Cada(interna)
    regla = None
    for arg in argumentos:
        regla = _unir(regla, _regla(arg, vistos))
    return regla


def _es_secreto(campo) -> bool:
    extra = campo.json_schema_extra
    return any(m is MARCA for m in campo.metadata) or (isinstance(extra, dict) and extra.get("secreto") is True)


def campos(modelo: type[BaseModel] | None, _vistos: frozenset = frozenset()) -> dict:
    """{campo: True} para cada secreto, {campo: {...}} para cada modelo anidado que trae alguno y {campo: _Cada(...)}
    para un diccionario cuyos valores son secretos o modelos con secretos."""
    if modelo is None or modelo in _vistos:
        return {}
    vistos = _vistos | {modelo}
    arbol: dict = {}
    for nombre, campo in modelo.model_fields.items():
        regla = True if _es_secreto(campo) else _regla(campo.annotation, vistos)
        if regla is not None:
            arbol[nombre] = regla
    return arbol


def _tapar(valor, regla):
    if regla is True:
        return valor if valor in (None, "") else OCULTO
    if isinstance(valor, list | tuple):
        return [_tapar(v, regla) for v in valor]
    if not isinstance(valor, dict):
        return valor
    if isinstance(regla, _Cada):
        return {llave: _tapar(v, regla.regla) for llave, v in valor.items()}
    return {llave: _tapar(v, regla[llave]) if llave in regla else v for llave, v in valor.items()}


def enmascarar(modelo: type[BaseModel] | None, datos):
    """Los mismos datos con cada secreto del esquema de `modelo` como "***". Acepta lo que llegó sin validar."""
    arbol = campos(modelo)
    return _tapar(datos, arbol) if arbol else datos


def _extraer(valor, regla, ruta: str, salida: dict) -> None:
    if regla is True:
        salida[ruta] = valor
        return
    if isinstance(valor, list | tuple):
        for i, v in enumerate(valor):
            _extraer(v, regla, f"{ruta}[{i}]", salida)
        return
    if not isinstance(valor, dict):
        return
    if isinstance(regla, _Cada):
        for llave, v in valor.items():
            _extraer(v, regla.regla, f"{ruta}[{json.dumps(str(llave), ensure_ascii=False)}]", salida)
        return
    for llave, sub in regla.items():
        if llave in valor:
            _extraer(valor[llave], sub, f"{ruta}.{llave}", salida)


def huella(modelo: type[BaseModel] | None, entrada: BaseModel | None) -> str:
    """HMAC-SHA256 (con SECRET_KEY) de los secretos de una entrada ya validada; vacío si no trae ninguno."""
    arbol = campos(modelo)
    if not arbol or entrada is None:
        return ""
    valores: dict = {}
    _extraer(entrada.model_dump(mode="python"), arbol, "", valores)
    if not valores:
        return ""
    texto = json.dumps(valores, sort_keys=True, ensure_ascii=False, default=str)
    llave = f"djangom.acciones.secretos:{settings.SECRET_KEY}".encode()
    return hmac.new(llave, texto.encode(), hashlib.sha256).hexdigest()
