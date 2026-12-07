"""Acciones del canal web: configurarlo y ver a sus visitantes, con los permisos y el alcance de `bandeja`. Contestarles
es `bandeja.responder`. Lo del visitante anónimo (`publico.py`) no es acción: no hay usuario del CRM que lo haga.

El correo declarado viene del visitante: marca el contexto y viaja con `contaminado: true` y `correo_verificado: false`.
"""

from django.core.exceptions import ValidationError
from pydantic import Field

from djangom import contexto, permisos
from djangom.acciones import Efecto, Entrada, PaginaIn, accion, paginar
from djangom.bandeja.models import Bandeja

from . import servicios
from .canal import SLUG
from .models import VisitanteWeb
from .publico import opciones
from .seguridad import origenes_de

VER = "bandeja.ver"
EDITAR = "bandeja.editar"
ADMINISTRAR = "bandeja.administrar"

SIN_ACCION = {"fragmento": "lo arma y lo devuelve canal_web.configuracion"}


def resumen_visitante(v: VisitanteWeb) -> dict:
    return {
        "id": v.pk, "bandeja": v.identidad.bandeja_id, "identidad": v.identidad_id,
        "correo_declarado": v.correo_declarado, "correo_verificado": False, "contacto": v.identidad.contacto_id,
        "origen": v.origen, "creado": v.creado.isoformat(),
        "revocado_en": v.revocado_en.isoformat() if v.revocado_en else None, "contaminado": True,
    }  # fmt: skip


class IdIn(Entrada):
    id: int


class ConfigurarIn(Entrada):
    id: int
    origenes: list[str] | None = Field(None, max_length=50, description="Orígenes exactos, como https://www.ejemplo.com.")
    adjuntos: bool | None = Field(None, description="Si el visitante puede subir archivos.")


class VisitantesIn(PaginaIn):
    bandeja_id: int


def _configuracion(b: Bandeja) -> dict:
    if b.canal != SLUG:
        raise ValidationError({"id": "Esa bandeja no es del canal web."})
    return {"id": b.pk, "clave": str(b.clave), "origenes": sorted(origenes_de(b)), "opciones": opciones(b),
            "fragmento": servicios.fragmento(b)}  # fmt: skip


@accion("canal_web.configurar", permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, entrada=ConfigurarIn, modelo=Bandeja,
        evento="canal_web.configurado", servicio=servicios.configurar)  # fmt: skip
def configurar(usuario, b: Bandeja, datos: ConfigurarIn):
    """Fija los orígenes permitidos y si se pueden subir archivos. Solo cambia lo que venga. Sin orígenes, el widget
    rechaza toda petición."""
    return _configuracion(servicios.configurar(usuario, b, origenes=datos.origenes, adjuntos=datos.adjuntos))


@accion("canal_web.configuracion", permiso=VER, efecto=Efecto.LEE, entrada=IdIn, modelo=Bandeja)
def configuracion(usuario, b: Bandeja, datos: IdIn):
    """Los orígenes, los límites y el fragmento de HTML que se pega en el sitio."""
    return _configuracion(b)


@accion("canal_web.visitantes", permiso=VER, efecto=Efecto.LEE, entrada=VisitantesIn)
def visitantes(usuario, datos: VisitantesIn):
    """Los visitantes de una bandeja, del más nuevo al más viejo. El correo es el que ellos dijeron, sin verificar."""
    qs = permisos.visibles(usuario, VisitanteWeb.objects.select_related("identidad"))
    filas, pagina = paginar(qs.filter(identidad__bandeja_id=datos.bandeja_id), datos)
    if filas:
        contexto.contaminar()
    return {**pagina, "visitantes": [resumen_visitante(v) for v in filas]}


@accion("canal_web.visitante", permiso=VER, efecto=Efecto.LEE, entrada=IdIn, modelo=VisitanteWeb)
def visitante(usuario, v: VisitanteWeb, datos: IdIn):
    """Un visitante. El correo es el que él dijo, sin verificar: para ligarlo a un contacto, `bandeja.ligar_contacto`."""
    contexto.contaminar()
    return resumen_visitante(v)


@accion("canal_web.revocar", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=IdIn, modelo=VisitanteWeb,
        evento="canal_web.visitante_revocado", servicio=servicios.revocar)  # fmt: skip
def revocar(usuario, v: VisitanteWeb, datos: IdIn):
    """Invalida sus fichas de inmediato: abuso, o una ficha filtrada. Si vuelve, es un visitante nuevo."""
    v = servicios.revocar(usuario, v)
    return {"id": v.pk, "revocado_en": v.revocado_en.isoformat()}
