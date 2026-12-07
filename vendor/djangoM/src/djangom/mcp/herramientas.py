"""De acción a herramienta MCP y de llamada a resultado.

Una herramienta por acción visible para el usuario y la concesión (nunca una genérica). `confirmacion`, `simular` y
`clave_idempotencia` van como argumentos opcionales de cada herramienta, no en `_meta`: el modelo solo llena
argumentos, y tiene que poder repetir la llamada con `confirmacion=<id>` cuando una persona la apruebe.
"""

import copy
import json

from django.core.exceptions import ImproperlyConfigured
from django.core.serializers.json import DjangoJSONEncoder

from djangom import acciones
from djangom.acciones import registro
from djangom.acciones.ejecutor import CLAVE_MAX, catalogo
from djangom.acciones.registro import Accion, Efecto
from djangom.acciones.rest import codigo_de
from djangom.conf import ajuste

EXTRAS = ("confirmacion", "simular", "clave_idempotencia")
DESTRUCTIVOS = {Efecto.DESTRUCTIVA, Efecto.DINERO, Efecto.FISCAL}


class ParametrosInvalidos(Exception):
    """Error de protocolo (-32602): herramienta desconocida o argumentos que no son objeto."""


def nombre_herramienta(nombre_accion: str) -> str:
    """El único lugar donde se decide el nombre. De fábrica `ventas__enviar`: las API de Claude y de OpenAI solo
    admiten `^[a-zA-Z0-9_-]{1,64}$` en un nombre de herramienta, así que un cliente que no traduzca el punto (válido
    en la spec de MCP) falla; `DJANGOM["MCP_SEPARADOR"] = "."` lo vuelve `ventas.enviar`. La vuelta se hace por la
    tabla de `visibles`."""
    separador = ajuste("MCP_SEPARADOR", "__")
    if separador == ".":
        return nombre_accion
    nombre = nombre_accion.replace(".", separador)
    if len(nombre) > 64:
        raise ImproperlyConfigured(f"La acción {nombre_accion!r} no cabe como herramienta ({nombre!r}: hasta 64).")
    return nombre


def _sin_choques() -> None:
    """Un segmento puede llevar `_` (`x.a__b`), así que con `__` dos acciones pueden dar la misma herramienta; la
    vuelta por `visibles` despacharía la que quedó al final. Se revisa sobre todo el registro, no solo lo visible."""
    vistas: dict[str, str] = {}
    for nombre in registro.todas_por_nombre():
        herramienta = nombre_herramienta(nombre)
        if herramienta in vistas:
            raise ImproperlyConfigured(
                f"{nombre!r} y {vistas[herramienta]!r} dan la misma herramienta {herramienta!r}."
            )
        vistas[herramienta] = nombre


def visibles(usuario) -> dict[str, Accion]:
    """{nombre de herramienta: acción} con el contexto en curso (vía mcp y alcance de la concesión)."""
    _sin_choques()
    return {nombre_herramienta(a.nombre): a for a in catalogo(usuario)}


def esquema(a: Accion) -> dict:
    s = copy.deepcopy(a.esquema())
    s["type"] = "object"
    props = s.setdefault("properties", {})
    choque = set(props) & set(EXTRAS)
    if choque:
        raise ImproperlyConfigured(f"{a.nombre}: los campos {sorted(choque)} están reservados por djangom.mcp.")
    props["confirmacion"] = {
        "type": "integer",
        "description": "Id de una confirmación que una persona ya aprobó en el CRM. Solo para repetir, con los "
        "mismos datos, una llamada que respondió que necesitaba confirmación.",
    }
    if not a.lee:
        props["clave_idempotencia"] = {
            "type": "string",
            "maxLength": CLAVE_MAX,
            "description": "Texto único por operación: si repites la llamada con la misma clave, no se hace dos veces.",
        }
        if not a.externa:
            props["simular"] = {
                "type": "boolean",
                "description": "true: dice lo que pasaría sin guardar nada.",
            }
    return s


def herramienta(a: Accion) -> dict:
    descripcion = (a.descripcion or a.nombre).strip()
    return {
        "name": nombre_herramienta(a.nombre),
        "title": a.nombre,
        "description": f"{descripcion}\n\nEfecto: {a.efecto.value}.",
        "inputSchema": esquema(a),
        "annotations": {
            "readOnlyHint": a.lee,
            "destructiveHint": a.efecto in DESTRUCTIVOS,
            "idempotentHint": a.lee,
            "openWorldHint": a.externa,
        },
    }


def _texto(valor) -> dict:
    return {"type": "text", "text": json.dumps(valor, ensure_ascii=False, cls=DjangoJSONEncoder)}


def _detalle(error: acciones.ErrorDeAccion) -> str:
    partes = [f"{e['campo']}: {e['mensaje']}" if e.get("campo") else e.get("mensaje", "") for e in error.errores]
    return f"{error.mensaje} {'; '.join(partes)}".strip() if partes else error.mensaje


def resultado_de_error(error: acciones.ErrorDeAccion, url_confirmaciones: str) -> dict:
    estructura = {
        "error": type(error).__name__,
        "mensaje": error.mensaje,
        "errores": error.errores,
        "codigo": codigo_de(error),
    }
    texto = _detalle(error)
    if isinstance(error, acciones.RequiereConfirmacion) and error.confirmacion is not None:
        estructura["confirmacion"] = error.confirmacion
        estructura["url_confirmaciones"] = url_confirmaciones
        donde = f" en {url_confirmaciones}" if url_confirmaciones else " en el CRM (Confirmaciones de agentes)"
        texto = (
            f"{error.mensaje} Esta llamada no se hizo: una persona tiene que aprobarla{donde}. Avisa al usuario; "
            f"cuando la apruebe, repite exactamente la misma llamada, con los mismos datos y "
            f'"confirmacion": {error.confirmacion}. No la repitas antes: volverá a pedir aprobación.'
        )
    return {"content": [{"type": "text", "text": texto}], "structuredContent": estructura, "isError": True}


def llamar(usuario, nombre: str, argumentos, url_confirmaciones: str) -> dict:
    a = visibles(usuario).get(nombre)
    if a is None:
        raise ParametrosInvalidos(f"Herramienta desconocida: {nombre!r}.")
    if argumentos is None:
        argumentos = {}
    if not isinstance(argumentos, dict):
        raise ParametrosInvalidos("`arguments` debe ser un objeto.")
    datos = {k: v for k, v in argumentos.items() if k not in EXTRAS}
    confirmacion = argumentos.get("confirmacion")
    simular = argumentos.get("simular", False)
    clave = argumentos.get("clave_idempotencia", "")
    if (
        not (confirmacion is None or (isinstance(confirmacion, int) and not isinstance(confirmacion, bool)))
        or not isinstance(simular, bool)
        or not isinstance(clave, str)
    ):
        error = acciones.EntradaInvalida("`confirmacion` es un entero, `simular` un booleano y la clave un texto.")
        return resultado_de_error(error, url_confirmaciones)
    try:
        hecho = acciones.ejecutar(
            a.nombre, usuario, datos, simular=simular, clave_idempotencia=clave, confirmacion=confirmacion
        )
    except acciones.ErrorDeAccion as error:
        return resultado_de_error(error, url_confirmaciones)
    estado = "simulada" if hecho.simulada else ("repetida" if hecho.repetida else "ok")
    estructura = json.loads(
        json.dumps({"resultado": estado, "ejecucion": hecho.ejecucion, "salida": hecho.salida}, cls=DjangoJSONEncoder)
    )
    return {"content": [_texto(estructura)], "structuredContent": estructura, "isError": False}
