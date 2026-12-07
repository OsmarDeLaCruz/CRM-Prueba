"""Registro de acciones: cada operación del CRM, una vez, con su permiso; de aquí salen la UI, MCP, el asistente y la CLI.

App de Django (`djangom.acciones`, label `djangom_acciones`). Cada módulo declara sus acciones en `acciones.py`, que se
carga solo en `ready()`. Una vista que escribe llama al ejecutor, no a `servicios.py`, para que lo que hace una persona
y lo que hace un agente pasen por las mismas revisiones (docs/plataforma.md).

    from djangom import acciones

    hecho = acciones.ejecutar("ventas.enviar", request.user, {"id": pk, "nota": nota})
    hecho.valor            # la Venta, para armar la respuesta
    acciones.ejecutar("ventas.enviar", usuario, {"id": 7}, via="cli", simular=True)
    acciones.lote([("contactos.crear", {...}), ("ventas.crear", {...})], usuario)

    python manage.py accion catalogo
    python manage.py accion ejecutar ventas.enviar --usuario ana --datos '{"id": 7}' --simular
    python manage.py accion ejecutar ventas.enviar --token dm_… --datos '{"id": 7}'

Entradas comunes: `PeriodoIn` (mes, rango, año o atajo) y `PaginaIn` con `paginar` (ver `entradas`). La instantánea
del catálogo en tests/catalogo_acciones.json atrapa un esquema que cambia sin subir `version` (ver `instantanea`).

Fase 2 (docs/plataforma.md): tokens de agente (`tokens`), confirmación humana y topes en el alcance (`compuertas`) y
el adaptador REST (`urls`: catálogo y ejecutar con `Authorization: Bearer`). Pantallas de tokens y confirmaciones en
`urls_crm`. MCP y el asistente solo ponen su transporte: autentican, y corren cada llamada dentro de
`contexto.usar(via=..., token_id=..., alcance=...)` (o `tokens.usar_token(token)`); un RequiereConfirmacion trae el id
de la Confirmacion que una persona aprueba en el CRM, y la misma llamada con `confirmacion=<id>` corre una vez.

Ajustes (`DJANGOM`): ACCIONES_AGENTES (alcance del agente; ver `alcance`), ACCIONES_PERMISOS (True: registra el módulo
«agentes»), ACCIONES_TOKEN_DIAS_MAX (365), ACCIONES_CONFIRMACION_MINUTOS (60), ACCIONES_RESERVA_MINUTOS (10).
"""

from .errores import (
    AccionDesconocida,
    ClaveEnConflicto,
    ConfirmacionInvalida,
    EnCurso,
    EntradaInvalida,
    ErrorDeAccion,
    FueraDeAlcance,
    LimiteDeTasa,
    NoEncontrado,
    NoSimulable,
    ReglaDeNegocio,
    RequiereConfirmacion,
    SinPermiso,
    TokenInvalido,
    TopeExcedido,
)
from .registro import CUENTA_PROPIA, Accion, Efecto, Entrada, Repetida, accion
from .secretos import Secreto

# Lo que toca modelos se importa al usarse: Django importa este paquete antes de tener listas las apps.
_PEREZOSOS = {
    "PaginaIn": "entradas",
    "PeriodoIn": "entradas",
    "paginar": "entradas",
    "Hecho": "ejecutor",
    "catalogo": "ejecutor",
    "ejecutar": "ejecutor",
    "lote": "ejecutor",
    "crear_cuenta_de_servicio": "cuentas",
    "autenticar": "tokens",
    "crear_token": "tokens",
    "usar_token": "tokens",
}

__all__ = [
    "CUENTA_PROPIA",
    "Accion",
    "AccionDesconocida",
    "ClaveEnConflicto",
    "ConfirmacionInvalida",
    "Efecto",
    "EnCurso",
    "Entrada",
    "EntradaInvalida",
    "ErrorDeAccion",
    "FueraDeAlcance",
    "LimiteDeTasa",
    "NoEncontrado",
    "NoSimulable",
    "ReglaDeNegocio",
    "Repetida",
    "RequiereConfirmacion",
    "Secreto",
    "SinPermiso",
    "TokenInvalido",
    "TopeExcedido",
    "accion",
    *_PEREZOSOS,
]


def __getattr__(nombre: str):
    modulo = _PEREZOSOS.get(nombre)
    if modulo is None:
        raise AttributeError(f"module {__name__!r} has no attribute {nombre!r}")
    from importlib import import_module

    return getattr(import_module(f".{modulo}", __name__), nombre)
