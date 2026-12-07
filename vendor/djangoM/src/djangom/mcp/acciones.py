"""Acciones de djangom.mcp: las conexiones de agentes (concesiones OAuth). Solo una persona, en el CRM.

- `mcp.conexiones` (lee, `agentes.ver`): las propias; quien administra todo ve las de todos.
- `mcp.revocar_conexion` (configuracion, `agentes.editar`): revoca la concesión y su familia de tokens.
"""

from django.db.models import Exists, OuterRef
from oauth2_provider.models import get_refresh_token_model
from pydantic import Field

from djangom.acciones.errores import NoEncontrado
from djangom.acciones.registro import Efecto, Entrada, accion

from . import concesiones

PERSONA = "Las conexiones de agentes las maneja una persona en el CRM."

SIN_ACCION = {
    "crear": "la llama la pantalla de consentimiento de OAuth, dentro del flujo de DOT",
    "ligar_codigo": "la llama el validador de DOT al emitir el código",
    "ligar_familia": "la llama el validador de DOT al emitir el token",
    "de_token": "autentica cada llamada MCP; no cambia nada del CRM",
}


def _momento(valor):
    return valor.isoformat() if valor is not None else None


def resumen(c, activa: bool | None = None) -> dict:
    return {
        "id": c.pk,
        "cliente": c.cliente,
        "aplicacion": c.aplicacion.name or c.aplicacion.client_id,
        "usuario": {"id": c.usuario_id, "nombre": c.usuario.get_username()},
        "alcance": c.alcance,
        "creada": _momento(c.creada),
        "ultimo_uso": _momento(c.ultimo_uso),
        "revocada_en": _momento(c.revocada_en),
        "activa": c.revocada_en is None if activa is None else activa,
    }


class ConexionesIn(Entrada):
    inactivas: bool = False
    limite: int = Field(default=100, ge=1, le=500)


@accion("mcp.conexiones", permiso="agentes.ver", efecto=Efecto.LEE, entrada=ConexionesIn, solo_personas=PERSONA)
def listar(usuario, datos: ConexionesIn):
    """Las conexiones de agentes de IA (Claude, ChatGPT) que autorizaste, de la más nueva a la más vieja. Sin
    `inactivas`, solo las que siguen con tokens vivos."""
    vivos = get_refresh_token_model().objects.filter(token_family=OuterRef("familia"), revoked__isnull=True)
    qs = concesiones.visibles(usuario).annotate(viva=Exists(vivos))
    if not datos.inactivas:
        qs = qs.filter(revocada_en__isnull=True, viva=True)
    total = qs.count()
    filas = list(qs[: datos.limite])
    return {
        "total": total,
        "ocultas": max(total - len(filas), 0),
        "conexiones": [resumen(c, c.revocada_en is None and c.viva) for c in filas],
    }


class ConexionIn(Entrada):
    id: int


@accion("mcp.revocar_conexion", permiso="agentes.editar", efecto=Efecto.CONFIGURACION, entrada=ConexionIn,
        evento="mcp.conexion_revocada", servicio=concesiones.revocar, solo_personas=PERSONA)  # fmt: skip
def revocar(usuario, datos: ConexionIn):
    """Revoca una conexión de agente: sus tokens dejan de servir de inmediato. Es para siempre."""
    c = concesiones.visibles(usuario).filter(pk=datos.id).first()
    if c is None:
        raise NoEncontrado(f"No se encontró la conexión {datos.id}.")
    return resumen(concesiones.revocar(c, usuario), False)
