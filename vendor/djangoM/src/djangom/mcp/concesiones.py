"""Concesiones: crear al consentir, ligar al código y a la familia de tokens, encontrar la de un access token y revocar.

El alcance de una concesión tiene el formato de ACCIONES_AGENTES (`{"ver": [...], "mover": [...]}`) y se pasa tal cual
a `contexto.usar(alcance=...)`: solo angosta lo que el rol y el alcance global ya permiten.
"""

import hashlib
from datetime import timedelta
from urllib.parse import urlsplit

from django.core.exceptions import ObjectDoesNotExist
from django.urls import reverse
from django.utils import timezone
from oauth2_provider.models import get_access_token_model, get_refresh_token_model

from djangom import contexto, permisos
from djangom.acciones.ejecutor import catalogo
from djangom.conf import ajuste

from .ajustes import SCOPE
from .models import Concesion

PERMISO_CONECTAR = "agentes.editar"


def huella(valor: str) -> str:
    return hashlib.sha256(valor.encode()).hexdigest()


def normal(url: str) -> str:
    return (url or "").strip().rstrip("/")


def recurso(request) -> str:
    """La URL canónica del MCP: MCP_RECURSO (detrás de un proxy) o la que arma Django con la petición."""
    fijo = ajuste("MCP_RECURSO", "")
    return normal(fijo) if fijo else normal(request.build_absolute_uri(reverse("djangom_mcp:mcp")))


def url_prm(request) -> str:
    """El documento RFC 9728 en su forma de sub-ruta: /.well-known/oauth-protected-resource/<ruta del MCP>."""
    partes = urlsplit(recurso(request))
    return f"{partes.scheme}://{partes.netloc}/.well-known/oauth-protected-resource{partes.path}"


def emisor(request) -> str:
    partes = urlsplit(recurso(request))
    return f"{partes.scheme}://{partes.netloc}"


def opciones(usuario) -> list[dict]:
    """Lo que la persona puede conceder, por módulo: [{modulo, lee: [...], mueve: [...]}]. Lo marcado `solo_personas`
    no sale: el catálogo de una vía de agente ya no lo lista."""
    with contexto.usar(via="mcp"):
        visibles_ = catalogo(usuario)
    modulos: dict[str, dict] = {}
    for a in visibles_:
        nombre = a.nombre.split(".")[0]
        m = modulos.setdefault(nombre, {"modulo": nombre, "lee": [], "mueve": [], "total": 0})
        parrafo = " ".join((a.descripcion or "").split("\n\n")[0].split())
        m["lee" if a.lee else "mueve"].append({"nombre": a.nombre, "efecto": a.efecto.value, "descripcion": parrafo})
        m["total"] += 1
    return [modulos[k] for k in sorted(modulos)]


def alcance_de(usuario, ver: list[str], mover: list[str]) -> dict:
    """El alcance de lo marcado al consentir; lo que no se le ofreció a esa persona se ignora."""
    disponibles = {m["modulo"]: m for m in opciones(usuario)}
    return {
        "ver": [f"{m}.*" for m in sorted(set(ver)) if m in disponibles and disponibles[m]["lee"]],
        "mover": [f"{m}.*" for m in sorted(set(mover)) if m in disponibles and disponibles[m]["mueve"]],
    }


def host_cliente(aplicacion, redirect_uri: str = "") -> str:
    """Lo que la persona debe reconocer: el host del client_id (CIMD) o, si no es URL, el del redirect."""
    cid = aplicacion.client_id or ""
    if cid.startswith("https://"):
        return urlsplit(cid).hostname or cid
    return urlsplit(redirect_uri).hostname or aplicacion.name or cid


def crear(usuario, aplicacion, alcance: dict, recurso_: str, cliente: str) -> Concesion:
    return Concesion.objects.create(
        usuario=usuario, aplicacion=aplicacion, alcance=alcance, recurso=recurso_, cliente=cliente[:300]
    )


def ligar_codigo(pk, usuario, aplicacion, codigo: str) -> None:
    if pk:
        Concesion.objects.filter(
            pk=pk, usuario=usuario, aplicacion=aplicacion, familia__isnull=True, codigo="", revocada_en__isnull=True
        ).update(codigo=huella(codigo))


def ligar_familia(codigo: str, aplicacion, refresh: str) -> None:
    rt = get_refresh_token_model().objects.filter(token_checksum=huella(refresh)).first()
    if rt is None or rt.token_family is None:
        return
    Concesion.objects.filter(codigo=huella(codigo), aplicacion=aplicacion, familia__isnull=True).update(
        familia=rt.token_family, codigo=""
    )


def _familia(at):
    try:
        return at.refresh_token.token_family
    except ObjectDoesNotExist:
        pass
    return at.source_refresh_token.token_family if at.source_refresh_token_id else None


def de_token(valor: str, recurso_: str) -> Concesion | None:
    """La concesión vigente del access token, solo si el token es para este recurso (RFC 8707) y trae el scope.
    Un token sin `resource` no entra: DOT lo trataría como irrestricto."""
    if not valor or len(valor) > 500:
        return None
    at = (
        get_access_token_model()
        .objects.select_related("user", "application", "source_refresh_token")
        .filter(token_checksum=huella(valor))
        .first()
    )
    if at is None or not at.is_valid([SCOPE]) or at.user is None or not at.user.is_active:
        return None
    if normal(recurso_) not in [normal(r) for r in (at.resource or []) if isinstance(r, str)]:
        return None
    familia = _familia(at)
    if familia is None:
        return None
    concesion = (
        Concesion.objects.select_related("usuario")
        .filter(familia=familia, usuario=at.user, aplicacion=at.application, revocada_en__isnull=True)
        .first()
    )
    if concesion is None:
        return None
    ahora = timezone.now()
    if concesion.ultimo_uso is None or concesion.ultimo_uso < ahora - timedelta(minutes=1):
        Concesion.objects.filter(pk=concesion.pk).update(ultimo_uso=ahora)
    return concesion


def visibles(persona):
    """Las concesiones canjeadas de la persona; quien administra todo ve las de todos."""
    qs = Concesion.objects.select_related("usuario", "aplicacion").filter(familia__isnull=False)
    return qs if permisos.es_admin(persona) else qs.filter(usuario=persona)


def revocar(concesion: Concesion, por=None) -> Concesion:
    """Para siempre: marca la concesión y revoca su familia de tokens (DOT borra sus access tokens)."""
    Concesion.objects.filter(pk=concesion.pk, revocada_en__isnull=True).update(
        revocada_en=timezone.now(), revocada_por=por
    )
    if concesion.familia:
        get_refresh_token_model().revoke_family(concesion.familia)
    concesion.refresh_from_db()
    return concesion
