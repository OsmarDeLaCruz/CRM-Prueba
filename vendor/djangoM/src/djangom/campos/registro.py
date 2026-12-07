"""Qué modelos admiten campos: los que el proyecto registra en `ready()` y traen `extra` JSON.

Registrar un modelo también le da sus dos acciones de valores (ver `acciones.registrar_acciones`): el ejecutor revisa
el permiso de una acción antes de saber sobre qué registro corre, y solo una acción por modelo puede pedir el permiso
del registro destino sin exigir además un nivel en el módulo «campos».
"""

from dataclasses import dataclass

from django.apps import apps
from django.core import checks
from django.core.exceptions import FieldDoesNotExist, ImproperlyConfigured, ValidationError
from django.db import models

_registrados: dict[str, "Registrado"] = {}
_conectados = False


@dataclass(frozen=True)
class Registrado:
    modelo: type
    modulo: str

    @property
    def etiqueta(self) -> str:
        return self.modelo._meta.label_lower


def tiene_extra(modelo) -> bool:
    try:
        return isinstance(modelo._meta.get_field("extra"), models.JSONField)
    except FieldDoesNotExist:
        return False


def registrar(modelo, *, modulo: str | None = None) -> None:
    """`modulo`: el de djangom.permisos que protege al registro destino; por defecto, su app sin «djangom_»."""
    modulo = modulo or modelo._meta.app_label.removeprefix("djangom_")
    etiqueta = modelo._meta.label_lower
    previo = _registrados.get(etiqueta)
    if previo is not None:
        if previo.modulo != modulo:
            raise ImproperlyConfigured(f"{etiqueta} ya está registrado en campos con el módulo «{previo.modulo}».")
        return
    _registrados[etiqueta] = Registrado(modelo, modulo)
    if tiene_extra(modelo):
        from .acciones import registrar_acciones

        registrar_acciones(modelo, modulo)


def olvidar(modelo) -> None:
    """Solo para pruebas: deja el registro y el catálogo de acciones como estaban."""
    from djangom.acciones import registro as catalogo

    etiqueta = modelo._meta.label_lower
    _registrados.pop(etiqueta, None)
    catalogo.quitar(f"campos.valores.{etiqueta}")
    catalogo.quitar(f"campos.escribir.{etiqueta}")


def registrados() -> list[Registrado]:
    return sorted(_registrados.values(), key=lambda r: r.etiqueta)


def admite(modelo) -> bool:
    return modelo._meta.label_lower in _registrados and tiene_extra(modelo)


def exigir(modelo) -> None:
    if not admite(modelo):
        raise ValidationError({"modelo": f"{modelo._meta.label_lower} no admite campos personalizados."})


def modelo_de(etiqueta: str):
    """La clase de «app_label.modelo» si admite campos; si no, ValidationError por el campo `modelo`."""
    try:
        modelo = apps.get_model(str(etiqueta))
    except (LookupError, ValueError):
        raise ValidationError({"modelo": f"{etiqueta} no admite campos personalizados."}) from None
    exigir(modelo)
    return modelo


def revisar(app_configs=None, **kwargs) -> list:
    from djangom.permisos import registro as permisos_registro

    errores = []
    for registrado in registrados():
        if not tiene_extra(registrado.modelo):
            errores.append(
                checks.Error(
                    f"{registrado.etiqueta} está registrado en djangom.campos y no tiene un JSONField `extra`.",
                    hint="Agrega extra = models.JSONField(default=dict, blank=True), o quítalo del registro.",
                    obj=registrado.modelo,
                    id="djangom_campos.E001",
                )
            )
        if registrado.modulo not in permisos_registro.modulos:
            errores.append(
                checks.Error(
                    f"{registrado.etiqueta}: el módulo de permisos «{registrado.modulo}» no está registrado.",
                    hint="Pasa modulo= a campos.registrar, o registra ese módulo con permisos.registrar_modulo.",
                    obj=registrado.modelo,
                    id="djangom_campos.E002",
                )
            )
    return errores


def conectar_checks() -> None:
    global _conectados
    if not _conectados:
        checks.register(revisar, checks.Tags.models)
        _conectados = True
