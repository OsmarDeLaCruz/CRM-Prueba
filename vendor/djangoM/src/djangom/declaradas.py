"""Clases que un proyecto declara (una Hoja, un Tablero, una Importacion) y que ganan sus acciones sin código extra.

    class HojaCuentas(Hoja):          # clave «cuentas»: acciones hoja.cuentas.editar_celda, …
        accion = "cuentas"            # opcional; sin él sale del nombre de la clase sin el prefijo
        accion = None                 # o así: sin acciones (su escritura ya pasa por otra acción)

La base anota cada subclase al crearse (`__init_subclass__`); el `acciones.py` del módulo, que solo se importa si
`djangom.acciones` está instalada, registra las acciones de las anotadas y de las que se declaren después. Una clase
local de una función (una prueba, una fábrica) no se anota: su nombre no es estable.

Vive fuera de `djangom.acciones` porque hoja, tablero e importar no lo necesitan instalado para funcionar.
"""

import re
from collections.abc import Callable

from django.core.exceptions import ImproperlyConfigured

CLAVE = re.compile(r"^[a-z][a-z_]*$")


def _serpiente(nombre: str) -> str:
    return re.sub(r"(?<!^)(?=[A-Z])", "_", nombre).lower()


class Declaradas:
    def __init__(self, prefijo: str, tipo: str):
        self.prefijo = prefijo  # «Hoja» en HojaCuentas
        self.tipo = tipo  # primer segmento de las acciones: «hoja»
        self._anotadas: list[type] = []
        self._por_clave: dict[str, type] = {}
        self._clave_de: dict[type, str] = {}
        self._registrar: Callable[[type, str], bool] | None = None

    def clave_de_clase(self, cls) -> str | None:
        if "<locals>" in cls.__qualname__:
            return None
        # `_Base` es una base privada para heredar (coebsa: `_ImportarContactos`); sus hijas sí se registran.
        # No vale `accion = None` en la base: se hereda por getattr y apaga también a las hijas.
        if cls.__name__.startswith("_") and not cls.__dict__.get("accion"):
            return None
        propia = cls.__dict__.get("accion", "")
        if getattr(cls, "accion", "") is None:
            return None
        if propia:
            clave = propia
        else:
            nombre = cls.__name__
            nombre = (
                nombre[len(self.prefijo) :] if nombre.startswith(self.prefijo) and nombre != self.prefijo else nombre
            )
            clave = _serpiente(nombre)
        if not CLAVE.match(clave):
            raise ImproperlyConfigured(
                f"{cls.__name__}: la clave de sus acciones {clave!r} no sirve (minúsculas y _); declara `accion`."
            )
        return clave

    def anotar(self, cls) -> None:
        self._anotadas.append(cls)
        if self._registrar is not None:
            self._dar_de_alta(cls)

    def al_cargar(self, registrar: Callable[[type, str], bool]) -> None:
        """`registrar(cls, clave)` da de alta las acciones de la clase y dice si lo hizo (False: no le tocan)."""
        self._registrar = registrar
        for cls in list(self._anotadas):
            self._dar_de_alta(cls)

    def _dar_de_alta(self, cls) -> None:
        clave = self.clave_de_clase(cls)
        if clave is None:
            return
        previa = self._por_clave.get(clave)
        if previa is not None:
            if previa is cls:
                return
            if (previa.__module__, previa.__qualname__) != (cls.__module__, cls.__qualname__):
                raise ImproperlyConfigured(
                    f"{cls.__name__} y {previa.__name__} dan la misma clave de acciones {clave!r}; declara `accion`."
                )
            # La misma clase importada otra vez (un reload): sus acciones ya existen y leen la clase por clave.
            self._clave_de.pop(previa, None)
            self._por_clave[clave] = cls
            self._clave_de[cls] = clave
            return
        if self._registrar(cls, clave):
            self._por_clave[clave] = cls
            self._clave_de[cls] = clave

    def clase(self, clave: str) -> type:
        return self._por_clave[clave]

    def nombre(self, cls, verbo: str) -> str | None:
        """El nombre de la acción `verbo` de la clase, o None si la clase no tiene acciones."""
        clave = self._clave_de.get(cls)
        return f"{self.tipo}.{clave}.{verbo}" if clave else None

    def registradas(self) -> dict[str, type]:
        return dict(self._por_clave)
