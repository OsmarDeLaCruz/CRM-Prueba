"""`{% adjuntos_de objeto as panel %}`: lo que pinta djangom/adjuntos/del_objeto.html, en tres consultas."""

from dataclasses import dataclass, field

from django import template
from django.contrib.contenttypes.models import ContentType
from django.urls import reverse

from djangom import permisos
from djangom.auditoria.bitacora import clave
from djangom.conf import ajuste

from .. import servicios
from ..models import Adjunto

register = template.Library()


@dataclass
class Documento:
    """Un documento de la lista: su versión vigente y las anteriores (de la más nueva a la primera)."""

    actual: Adjunto
    anteriores: list[Adjunto] = field(default_factory=list)


@dataclass
class Panel:
    objeto: object
    puede_ver: bool
    puede_editar: bool
    expediente: servicios.Expediente | None = None
    documentos: list[Documento] = field(default_factory=list)
    tipos: list = field(default_factory=list)
    url_subir: str = ""
    url_zip: str = ""
    siguiente: str = ""
    prefijo: str = ""
    extensiones: list[str] = field(default_factory=list)
    max_mb: int = 20
    max_por_envio: int = 10

    @property
    def accept(self) -> str:
        return ",".join(f".{e}" for e in self.extensiones)


def panel_de(objeto, usuario, siguiente: str = "") -> Panel:
    modulo = ajuste("ADJUNTOS_MODULO", "adjuntos")
    puede_editar = permisos.puede(usuario, modulo, "editar")
    p = Panel(objeto, puede_editar or permisos.puede(usuario, modulo, "ver"), puede_editar)
    if not p.puede_ver:
        return p
    ct = ContentType.objects.get_for_model(objeto)
    oid = clave(objeto)
    p.prefijo = f"dm-adj-{ct.pk}-{oid}"
    p.siguiente = siguiente
    p.expediente = servicios.expediente(objeto)
    p.tipos = [f.tipo for f in p.expediente.filas]
    todos = servicios.adjuntos_de(objeto).select_related("tipo", "subido_por").order_by("-subido_en", "-pk")
    por_grupo: dict = {}
    for adjunto in todos:
        por_grupo.setdefault(adjunto.grupo, []).append(adjunto)
    for versiones in por_grupo.values():
        actual = next((a for a in versiones if a.actual), None)
        if actual is not None:
            anteriores = sorted((a for a in versiones if not a.actual), key=lambda a: -a.version)
            p.documentos.append(Documento(actual, anteriores))
    p.documentos.sort(key=lambda d: (d.actual.subido_en, d.actual.pk), reverse=True)
    if len(p.documentos) >= 2:
        p.url_zip = reverse("djangom_adjuntos:zip", args=[ct.pk, oid])
    if puede_editar:
        p.url_subir = reverse("djangom_adjuntos:subir", args=[ct.pk, oid])
        p.extensiones = servicios.extensiones_permitidas()
        p.max_mb = ajuste("ADJUNTOS_MAX_MB", 20)
        p.max_por_envio = int(ajuste("ADJUNTOS_MAX_POR_ENVIO", 10))
    return p


@register.simple_tag(takes_context=True)
def adjuntos_de(context, objeto) -> Panel:
    request = context.get("request")
    usuario = getattr(request, "user", None) or context.get("user")
    return panel_de(objeto, usuario, request.get_full_path() if request is not None else "")
