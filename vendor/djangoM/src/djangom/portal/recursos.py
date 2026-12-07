"""Qué expone el portal: negado por defecto. El proyecto registra cada recurso con la función que lo acota al contacto
y los campos que salen; sin registro no hay ruta que lo muestre.

    registrar_recurso(
        "pedidos", "Pedidos", modelo=Pedido, acotar=lambda qs, contactos: qs.filter(cliente__in=contactos),
        campos=[("Folio", "folio"), ("Estado", "get_estado_display")], campo_fecha="fecha",
    )

Un recurso calculado no tiene modelo: `filas(contacto)` devuelve objetos o dicts ya acotados a ese contacto.
`acotar` recibe la lista de ids de contacto y devuelve un queryset del mismo modelo. `proyectar` es lo único que llega a
la plantilla: un campo nuevo del modelo no sale solo.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass

from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.db.models import QuerySet
from django.http import Http404

_registro: dict[str, "Recurso"] = {}


@dataclass(frozen=True)
class Recurso:
    clave: str
    nombre: str
    campos: tuple
    campos_detalle: tuple
    modelo: type | None = None
    acotar: Callable | None = None
    filas: Callable | None = None
    campo_fecha: str = ""
    pantalla: str = ""
    orden: int = 50


def _campos(campos, clave: str) -> tuple:
    campos = tuple(tuple(c) for c in campos or ())
    if not campos:
        raise ImproperlyConfigured(f"Recurso {clave!r}: nombra los campos visibles; no hay «todos».")
    for campo in campos:
        if len(campo) != 2 or not (callable(campo[1]) or isinstance(campo[1], str)):
            raise ImproperlyConfigured(f"Recurso {clave!r}: cada campo es (etiqueta, nombre o función).")
        if isinstance(campo[1], str) and (campo[1].startswith("_") or "." in campo[1] or campo[1] == "*"):
            raise ImproperlyConfigured(f"Recurso {clave!r}: {campo[1]!r} no es un campo; usa una función.")
    return campos


def registrar_recurso(clave: str, nombre: str, *, campos, modelo=None, acotar=None, filas=None, campos_detalle=None,
                      campo_fecha: str = "", pantalla: str = "", orden: int = 50) -> Recurso:  # fmt: skip
    """Registra un recurso; un error de configuración truena al arrancar, no deja un recurso abierto."""
    if clave in _registro:
        raise ImproperlyConfigured(f"El recurso {clave!r} ya está registrado.")
    if not clave.replace("_", "").isalnum():
        raise ImproperlyConfigured(f"Recurso {clave!r}: la clave va en la URL; solo letras, números y «_».")
    if (filas is None) == (modelo is None):
        raise ImproperlyConfigured(f"Recurso {clave!r}: da `modelo` con `acotar`, o `filas`.")
    if modelo is not None and not callable(acotar):
        raise ImproperlyConfigured(f"Recurso {clave!r}: un modelo sin `acotar` dejaría ver todo.")
    recurso = Recurso(
        clave=clave, nombre=nombre, campos=_campos(campos, clave),
        campos_detalle=_campos(campos_detalle or campos, clave), modelo=modelo, acotar=acotar, filas=filas,
        campo_fecha=campo_fecha, pantalla=pantalla, orden=orden,
    )  # fmt: skip
    _registro[clave] = recurso
    return recurso


def todos() -> list[Recurso]:
    return sorted(_registro.values(), key=lambda r: (r.orden, r.clave))


def de_clave(clave: str) -> Recurso | None:
    return _registro.get(clave)


def exigir(clave: str) -> Recurso:
    recurso = _registro.get(clave)
    if recurso is None:
        raise Http404("Recurso no registrado")
    return recurso


def copia() -> dict:
    return dict(_registro)


def restaurar(guardado: dict) -> None:
    _registro.clear()
    _registro.update(guardado)


def consulta(recurso: Recurso, cuenta) -> QuerySet:
    """Las filas de la cuenta. Un `acotar` que no devuelve un queryset del modelo es un bug que no debe pasar en silencio."""
    qs = recurso.acotar(recurso.modelo._default_manager.all(), [cuenta.contacto_id])
    if not isinstance(qs, QuerySet) or qs.model is not recurso.modelo:
        raise ImproperlyConfigured(f"Recurso {recurso.clave!r}: `acotar` debe devolver un queryset de su modelo.")
    return qs


def obtener(recurso: Recurso, cuenta, pk):
    """Un objeto de la cuenta o 404: ajeno, inexistente y mal formado responden igual."""
    if recurso.modelo is None:
        raise Http404("Recurso sin detalle")
    try:
        objeto = consulta(recurso, cuenta).filter(pk=pk).first()
    except (ValueError, ValidationError, OverflowError):
        objeto = None
    if objeto is None:
        raise Http404("No encontrado")
    return objeto


def _valor(objeto, fuente):
    if callable(fuente):
        return fuente(objeto)
    if isinstance(objeto, Mapping):
        return objeto.get(fuente, "")
    valor = getattr(objeto, fuente, "")
    return valor() if callable(valor) else valor


def proyectar(objeto, campos) -> list[dict]:
    return [{"etiqueta": etiqueta, "valor": _valor(objeto, fuente)} for etiqueta, fuente in campos]
