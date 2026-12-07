"""Lo que cada app de djangom instalada pide a los settings del proyecto, declarado en su propio AppConfig.

    class MiConfig(AppConfig):
        djangom_requiere = {"LLAVE": "para qué la necesita"}       # DJANGOM sin esta llave, el módulo no sirve
        djangom_middleware = ("djangom.web.middleware.SinNulosMiddleware", ...)   # recomendados en MIDDLEWARE

La lista vive junto al módulo que lee la llave, no aquí: un check que adivina las llaves se queda atrás del código
(coebsa descubrió ~25 leyendo docstrings). Una llave cuenta como puesta si está en DJANGOM con valor distinto de None
o "". Lo usan `djangom_check` y `verificar_produccion`.
"""

from dataclasses import dataclass

from django.apps import apps
from django.conf import settings

from djangom.conf import ajuste

SIN_VALOR = object()


@dataclass(frozen=True)
class Faltante:
    app: str
    tipo: str  # "llave" o "middleware"
    nombre: str
    motivo: str = ""


def apps_djangom():
    return [config for config in apps.get_app_configs() if config.name.startswith("djangom.")]


def faltantes() -> list[Faltante]:
    middleware = set(getattr(settings, "MIDDLEWARE", []))
    salida = []
    for config in apps_djangom():
        for llave, motivo in getattr(config, "djangom_requiere", {}).items():
            if ajuste(llave, SIN_VALOR) in (SIN_VALOR, None, ""):
                salida.append(Faltante(config.name, "llave", llave, motivo))
        for clase in getattr(config, "djangom_middleware", ()):
            if clase not in middleware:
                salida.append(Faltante(config.name, "middleware", clase))
    return salida
