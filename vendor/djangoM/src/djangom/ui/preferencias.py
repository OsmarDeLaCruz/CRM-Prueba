"""Preferencias de la persona con vencimiento (Creativo 2f73608, hatch-crm crm/vista_lista.py).

    modo = preferencia(request, "contactos.vista", "tabla")
    fijar_preferencia(request, "contactos.vista", "tarjetas")
    fijar_preferencia(request, "aviso.cfdi", True, vence=timedelta(days=7))   # «recuérdame en una semana»

Aceptan `request` o el usuario. Sin sesión, `preferencia` da el defecto y `fijar_preferencia` no guarda nada: una
página pública no falla por preguntar. Vencida es como si no existiera; la fila vieja se reescribe al fijar otra vez.
No es una acción: es estado de la pantalla de una persona, no un dato del negocio que un agente deba tocar.
"""

from datetime import datetime, timedelta

from django.db.models import Q
from django.utils import timezone

from djangom.conf import ajuste

from .models import Preferencia


def _usuario(request_o_usuario):
    usuario = getattr(request_o_usuario, "user", request_o_usuario)
    return usuario if getattr(usuario, "is_authenticated", False) else None


def preferencia(request_o_usuario, clave: str, defecto=None):
    """El valor guardado para `clave`, o `defecto` si no hay, ya venció o no hay sesión."""
    usuario = _usuario(request_o_usuario)
    if usuario is None:
        return defecto
    filas = list(
        Preferencia.objects.filter(usuario=usuario, clave=clave)
        .filter(Q(vence__isnull=True) | Q(vence__gt=timezone.now()))
        .values_list("valor", flat=True)[:1]
    )
    # Un valor JSON null guardado a propósito también cuenta como «sin preferencia».
    return defecto if not filas or filas[0] is None else filas[0]


def fijar_preferencia(request_o_usuario, clave: str, valor, vence: datetime | timedelta | None = None):
    """Guarda `valor` (cualquier cosa que quepa en JSON) para `clave`; `vence` es una fecha o un plazo desde ahora.
    Devuelve la Preferencia, o None sin sesión."""
    usuario = _usuario(request_o_usuario)
    if usuario is None:
        return None
    if isinstance(vence, timedelta):
        vence = timezone.now() + vence
    fila, _ = Preferencia.objects.update_or_create(
        usuario=usuario, clave=clave, defaults={"valor": valor, "vence": vence}
    )
    return fila


def olvidar_preferencia(request_o_usuario, clave: str) -> None:
    """Borra la preferencia: `preferencia` vuelve a dar el defecto."""
    usuario = _usuario(request_o_usuario)
    if usuario is not None:
        Preferencia.objects.filter(usuario=usuario, clave=clave).delete()


RIEL_FIJO = "ui.riel_fijo"


def riel_fijo(request_o_usuario) -> bool:
    """El menú abierto con rótulos desde 1200 px (riel.css, `data-dm-riel-fijo`) o el riel colapsado de siempre, según
    lo que eligió la persona con el botón de _riel.html (COEBSA, 2026-11-13). Sin elección, DJANGOM["RIEL_FIJO"]
    (False: la regla de todo CRM es el menú colapsado por defecto)."""
    return bool(preferencia(request_o_usuario, RIEL_FIJO, ajuste("RIEL_FIJO", False)))
