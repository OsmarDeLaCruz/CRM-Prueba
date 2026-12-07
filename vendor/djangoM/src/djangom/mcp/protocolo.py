"""JSON-RPC de MCP a mano, sin transporte: un mensaje entra, sale (estado HTTP, cuerpo o None).

Dos eras en el mismo endpoint, como pide la spec 2026-07-28 para servidores «dual-era»:
- moderna (2026-07-28): sin handshake ni sesión; cada petición trae su versión en `params._meta` y en las cabeceras
  `MCP-Protocol-Version`, `Mcp-Method` y, en tools/call, `Mcp-Name`. Si no coinciden: -32020; versión que no se sirve:
  -32022 con `data.supported`. Mismo orden de revisión que el SDK oficial.
- de handshake (2025-11-25 y anteriores): `initialize` responde capacidades sin abrir sesión real (no se emite
  `Mcp-Session-Id`); después tools/list y tools/call con la cabecera de versión de esa era.
"""

import logging

import djangom
from djangom.conf import ajuste

from . import herramientas

log = logging.getLogger(__name__)

MODERNAS = ("2026-07-28",)
LEGADAS = ("2025-11-25", "2025-06-18", "2025-03-26")
CLAVE_VERSION = "io.modelcontextprotocol/protocolVersion"
CLAVE_CAPACIDADES = "io.modelcontextprotocol/clientCapabilities"
CLAVE_SERVIDOR = "io.modelcontextprotocol/serverInfo"

PARSE, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS, INTERNAL = -32700, -32600, -32601, -32602, -32603
HEADER_MISMATCH, UNSUPPORTED_VERSION = -32020, -32022
ESTADO = {
    PARSE: 400,
    INVALID_REQUEST: 400,
    INVALID_PARAMS: 400,
    HEADER_MISMATCH: 400,
    UNSUPPORTED_VERSION: 400,
    METHOD_NOT_FOUND: 404,
}

INSTRUCCIONES = (
    "Herramientas de este CRM, con los permisos de la persona que conectó. Si una herramienta responde que necesita "
    "confirmación, pide a la persona que la apruebe en el CRM y repite la misma llamada con `confirmacion`. "
    "`simular: true` dice lo que pasaría sin guardar. `clave_idempotencia` evita duplicar una escritura al reintentar."
)


class ErrorProtocolo(Exception):
    def __init__(self, codigo: int, mensaje: str, datos=None):
        super().__init__(mensaje)
        self.codigo, self.mensaje, self.datos = codigo, mensaje, datos


CACHEABLES = frozenset({"server/discover", "tools/list"})


def servidor() -> dict:
    return {"name": ajuste("MCP_NOMBRE", "djangom"), "version": getattr(djangom, "__version__", "0")}


def error(id_, codigo: int, mensaje: str, datos=None) -> tuple[int, dict]:
    cuerpo = {"code": codigo, "message": mensaje}
    if datos is not None:
        cuerpo["data"] = datos
    return ESTADO.get(codigo, 200), {"jsonrpc": "2.0", "id": id_, "error": cuerpo}


def decodificar(valor: str | None) -> str | None:
    """`=?base64?…?=` es como viaja un valor no ASCII en Mcp-Name; uno mal formado no coincide con nada."""
    if valor is None or not (valor.startswith("=?base64?") and valor.endswith("?=")):
        return valor
    import base64
    import binascii

    carga = valor[len("=?base64?") : -2]
    try:
        texto = base64.b64decode(carga, validate=True).decode()
    except (binascii.Error, UnicodeDecodeError):
        return None
    return texto if base64.b64encode(texto.encode()).decode() == carga else None


def era(metodo: str, params: dict, cabeceras) -> str:
    """La versión con la que se contesta, o ErrorProtocolo."""
    cabecera = cabeceras.get("mcp-protocol-version")
    meta = params.get("_meta")
    if cabecera in MODERNAS or (isinstance(meta, dict) and CLAVE_VERSION in meta):
        if not isinstance(meta, dict) or CLAVE_VERSION not in meta or CLAVE_CAPACIDADES not in meta:
            raise ErrorProtocolo(INVALID_PARAMS, f"params._meta debe traer {CLAVE_VERSION!r} y {CLAVE_CAPACIDADES!r}.")
        version = meta[CLAVE_VERSION]
        if cabecera is None or cabecera != version:
            raise ErrorProtocolo(HEADER_MISMATCH, "MCP-Protocol-Version no coincide con la versión de params._meta.")
        if cabeceras.get("mcp-method") != metodo:
            raise ErrorProtocolo(HEADER_MISMATCH, "Mcp-Method no coincide con el método del cuerpo.")
        if metodo == "tools/call" and params.get("name") is not None:
            if decodificar(cabeceras.get("mcp-name")) != params.get("name"):
                raise ErrorProtocolo(HEADER_MISMATCH, "Mcp-Name no coincide con params.name.")
        if version not in MODERNAS:
            raise ErrorProtocolo(
                UNSUPPORTED_VERSION,
                "Versión de protocolo no soportada.",
                {"supported": list(MODERNAS), "requested": version},
            )
        return version
    if cabecera is None:
        return "2025-03-26"  # la spec de handshake: sin cabecera se asume esa
    if cabecera in LEGADAS:
        return cabecera
    raise ErrorProtocolo(
        UNSUPPORTED_VERSION,
        "Versión de protocolo no soportada.",
        {"supported": [*MODERNAS, *LEGADAS], "requested": cabecera},
    )


def _despachar(metodo: str, params: dict, version: str, usuario, url_confirmaciones: str) -> dict:
    if metodo == "initialize":
        pedida = params.get("protocolVersion")
        return {
            "protocolVersion": pedida if pedida in LEGADAS else LEGADAS[0],
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": servidor(),
            "instructions": INSTRUCCIONES,
        }
    if metodo == "server/discover":
        return {
            "supportedVersions": list(MODERNAS),
            "capabilities": {"tools": {"listChanged": False}},
            "instructions": INSTRUCCIONES,
        }
    if metodo == "ping":
        return {}
    if metodo == "tools/list":
        return {"tools": [herramientas.herramienta(a) for a in herramientas.visibles(usuario).values()]}
    if metodo == "tools/call":
        nombre = params.get("name")
        if not isinstance(nombre, str):
            raise ErrorProtocolo(INVALID_PARAMS, "tools/call necesita `name`.")
        try:
            return herramientas.llamar(usuario, nombre, params.get("arguments"), url_confirmaciones)
        except herramientas.ParametrosInvalidos as e:
            raise ErrorProtocolo(INVALID_PARAMS, str(e)) from None
    raise ErrorProtocolo(METHOD_NOT_FOUND, f"Método desconocido: {metodo}.")


def atender(mensaje, cabeceras, usuario, url_confirmaciones: str = "") -> tuple[int, dict | None]:
    """`cabeceras` con llaves en minúsculas. Sin batches: la spec manda un mensaje por POST."""
    if not isinstance(mensaje, dict) or mensaje.get("jsonrpc") != "2.0" or not isinstance(mensaje.get("method"), str):
        return error(
            mensaje.get("id") if isinstance(mensaje, dict) else None, INVALID_REQUEST, "Petición JSON-RPC inválida."
        )
    if "id" not in mensaje:
        return 202, None  # notificación (notifications/initialized y otras): se acepta y no hay nada que hacer
    id_ = mensaje["id"]
    if isinstance(id_, bool) or not isinstance(id_, str | int):
        return error(None, INVALID_REQUEST, "El id debe ser texto o entero.")
    params = mensaje.get("params", {})
    if params is None:
        params = {}
    if not isinstance(params, dict):
        return error(id_, INVALID_PARAMS, "`params` debe ser un objeto.")
    metodo = mensaje["method"]
    try:
        version = LEGADAS[0] if metodo == "initialize" else era(metodo, params, cabeceras)
        resultado = _despachar(metodo, params, version, usuario, url_confirmaciones)
    except ErrorProtocolo as e:
        return error(id_, e.codigo, e.mensaje, e.datos)
    except Exception:
        log.exception("Error interno en %s", metodo)
        return error(id_, INTERNAL, "Error interno del servidor.")
    if version in MODERNAS:
        resultado = {"resultType": "complete", **resultado}
        if metodo in CACHEABLES:
            # 2026-07-28 los exige en estos resultados (el SDK oficial rechaza la respuesta sin ellos). Privado y ya
            # vencido: la lista depende del rol, la concesión y el alcance, que cambian sin aviso.
            resultado = {"cacheScope": "private", "ttlMs": 0, **resultado}
        resultado.setdefault("_meta", {})[CLAVE_SERVIDOR] = servidor()
    return 200, {"jsonrpc": "2.0", "id": id_, "result": resultado}
