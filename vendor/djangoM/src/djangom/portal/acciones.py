"""Acciones del personal sobre el portal. Las de la sesión del cliente (entrar, subir, pedir) no son acciones de agente:
viven en cliente.py y no pasan por el ejecutor, porque ahí no hay usuario del CRM que autorizar.

Dar acceso a alguien de fuera y decidir qué archivo sale son `solo_personas`: el texto del cliente llega a los agentes,
y una inyección en una solicitud no debe poder invitar a un correo ajeno ni publicar un archivo. Revocar sí es de agente:
cerrar nunca expone nada.

Atender una solicitud y revisar un documento sí son de agente, pero lo que escriben lo lee el cliente: un agente que ya
leyó texto de terceros podría filtrar datos por ahí. Con el contexto contaminado, o sobre un registro con `contaminado`
(`@accion(contamina=...)`, por cualquier vía y sin estado entre llamadas), no se aplican sin confirmación de una persona.
La pide el alcance del CRM (`"contaminado": {"confirmar": [...]}`, ver djangom.portal); si el CRM no la declara, la
llamada se niega en vez de pasar.

Toda lectura que devuelve texto del cliente marca el contexto como contaminado. Ninguna salida lleva tokens ni hashes.
"""

from typing import Literal

from django.utils import timezone
from pydantic import Field

from djangom import contexto, permisos
from djangom.acciones import (
    Efecto,
    Entrada,
    FueraDeAlcance,
    NoEncontrado,
    PaginaIn,
    PeriodoIn,
    accion,
    alcance,
    paginar,
    registro,
)
from djangom.adjuntos.models import Adjunto
from djangom.contactos.models import Contacto

from . import consultas, recursos, servicios
from .apps import MODULO
from .models import Acceso, CuentaPortal, EstadoSolicitud, EstatusRevision, RevisionDocumento, Solicitud

VER = f"{MODULO}.ver"
EDITAR = f"{MODULO}.editar"
SOLO_PERSONAS = "Dar acceso o publicar un archivo hacia afuera lo decide una persona en el CRM."

SIN_ACCION = {"normalizar_correo": "formato interno de invitar: el correo se normaliza dentro del servicio"}

# Lo público de cliente.py: cada función corre con la sesión de un cliente o sin sesión, nunca como un agente.
SIN_ACCION_CLIENTE = {
    "entrar": "sesión del cliente: su contraseña no pasa por un agente",
    "solicitar_recuperacion": "flujo sin sesión desde la pantalla de recuperar",
    "enlace_valido": "flujo sin sesión: quien tiene el enlace del correo",
    "enlaces_bloqueados": "flujo sin sesión: límite de tasa de los enlaces",
    "definir_contrasena": "flujo sin sesión: la persona pone su contraseña; nadie más la pone",
    "salir": "sesión del cliente",
    "tipos_pedidos": "sesión del cliente; el personal ve lo mismo en adjuntos.tipos",
    "subir_documento": "sesión del cliente; el personal sube por adjuntos.subir",
    "documentos_de": "sesión del cliente; el personal lee portal.documentos",
    "crear_solicitud": "sesión del cliente; el personal lee portal.solicitudes",
    "adjunto_descargable": "sesión del cliente: el alcance sale de su cuenta",
    "adjuntos_visibles_de": "sesión del cliente; el personal lee portal.adjuntos_visibles",
    "anotar_descarga": "bitácora: la escribe la vista que sirve el archivo",
}


def _momento(valor) -> str | None:
    return valor.isoformat() if valor is not None else None


def _cuenta(cuenta: CuentaPortal) -> dict:
    return {
        "id": cuenta.pk,
        "correo": cuenta.correo,
        "nombre": cuenta.nombre,
        "contacto": {"id": cuenta.contacto_id, "nombre": cuenta.contacto.nombre},
        "activa": cuenta.activa,
        "pendiente": cuenta.pendiente,
        "invitada_en": _momento(cuenta.invitada_en),
        "ultimo_acceso": _momento(cuenta.ultimo_acceso),
        "revocada_en": _momento(cuenta.revocada_en),
    }


def _revision(revision: RevisionDocumento) -> dict:
    return {
        "id": revision.pk,
        "adjunto": revision.adjunto_id,
        "nombre": revision.adjunto.nombre,
        "documento": str(revision.adjunto.tipo or ""),
        "mime": revision.adjunto.mime,
        "contacto": revision.contacto_id,
        "estatus": revision.estatus,
        "motivo": revision.motivo,
        "contaminado": revision.contaminado,
        "creado": _momento(revision.creado),
    }


def _solicitud(solicitud: Solicitud) -> dict:
    return {
        "id": solicitud.pk,
        "contacto": solicitud.contacto_id,
        "cuenta": solicitud.cuenta_id,
        "asunto": solicitud.asunto,
        "estado": solicitud.estado,
        "contaminado": solicitud.contaminado,
        "creada": _momento(solicitud.creada),
    }


def _solicitud_detalle(solicitud: Solicitud) -> dict:
    return {**_solicitud(solicitud), "detalle": solicitud.detalle, "respuesta": solicitud.respuesta,
            "atendida_en": _momento(solicitud.atendida_en)}  # fmt: skip


def _adjunto(adjunto: Adjunto) -> dict:
    return {"id": adjunto.pk, "nombre": adjunto.nombre, "mime": adjunto.mime, "actual": adjunto.actual,
            "visible": hasattr(adjunto, "visible_portal")}  # fmt: skip


def _dueno_visible(usuario, adjunto: Adjunto) -> None:
    """El personal solo publica archivos de registros que ve."""
    dueno = adjunto.objeto
    if dueno is None or not permisos.visibles(usuario, type(dueno)).filter(pk=dueno.pk).exists():
        raise NoEncontrado(f"No se encontró el adjunto {adjunto.pk}.")


def _de_terceros(objeto) -> bool:
    return objeto.contaminado


def _exigir_confirmacion_si_contaminado(nombre: str) -> None:
    """Corre con la compuerta ya pasada: si el alcance pide confirmar, el ejecutor ya exigió la aprobación. Sin esa regla
    en el CRM, el núcleo dejaría pasar la llamada, y el texto de un agente manipulado le llegaría al cliente."""
    ctx = contexto.actual()
    if ctx.es_agente and ctx.contaminado and not alcance.exige_confirmacion(registro.obtener(nombre), ctx):
        raise FueraDeAlcance(
            f"{nombre} escribe lo que lee el cliente y hay texto de terceros en la conversación (contexto contaminado): "
            f"lo decide una persona. Este CRM no declara la confirmación; agrégala en ACCIONES_AGENTES con "
            f"\"contaminado\": {{\"confirmar\": [\"{nombre}\"]}}."
        )


class InvitarIn(Entrada):
    contacto: int
    correo: str = Field(min_length=3, max_length=254)
    nombre: str = Field("", max_length=200)


@accion("portal.invitar", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=InvitarIn, externa=True,
        evento="portal.invitada", servicio=servicios.invitar, solo_personas=SOLO_PERSONAS)  # fmt: skip
def invitar(usuario, datos: InvitarIn):
    """Da acceso al portal a una persona para un contacto y le manda el enlace para poner su contraseña."""
    contacto = permisos.visibles(usuario, Contacto).filter(pk=datos.contacto).first()
    if contacto is None:
        raise NoEncontrado(f"No se encontró el contacto {datos.contacto}.")
    return _cuenta(servicios.invitar(contacto, datos.correo, usuario, nombre=datos.nombre))


class CuentaIn(Entrada):
    id: int


@accion("portal.reenviar_invitacion", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=CuentaIn, modelo=CuentaPortal,
        externa=True, evento="portal.invitacion_reenviada", servicio=servicios.reenviar_invitacion)  # fmt: skip
def reenviar_invitacion(usuario, cuenta, datos: CuentaIn):
    """Manda otro enlace al correo de la cuenta; el anterior deja de servir."""
    return _cuenta(servicios.reenviar_invitacion(cuenta, usuario))


class RevocarIn(CuentaIn):
    motivo: str = Field("", max_length=500)


@accion("portal.revocar", permiso=EDITAR, efecto=Efecto.DESTRUCTIVA, entrada=RevocarIn, modelo=CuentaPortal,
        evento="portal.revocada", servicio=servicios.revocar)  # fmt: skip
def revocar(usuario, cuenta, datos: RevocarIn):
    """La cuenta deja de entrar: sus sesiones vivas y sus enlaces mueren al instante."""
    return _cuenta(servicios.revocar(cuenta, usuario, datos.motivo))


@accion("portal.reactivar", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=CuentaIn, modelo=CuentaPortal, externa=True,
        evento="portal.reactivada", servicio=servicios.reactivar, solo_personas=SOLO_PERSONAS)  # fmt: skip
def reactivar(usuario, cuenta, datos: CuentaIn):
    """Vuelve a invitar a una cuenta revocada; su contraseña anterior ya no sirve."""
    return _cuenta(servicios.reactivar(cuenta, usuario))


class AdjuntoIn(Entrada):
    id: int


@accion("portal.marcar_visible", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=AdjuntoIn, modelo=Adjunto,
        evento="portal.adjunto_visible", servicio=servicios.marcar_visible, solo_personas=SOLO_PERSONAS)  # fmt: skip
def marcar_visible(usuario, adjunto, datos: AdjuntoIn):
    """El cliente dueño del registro podrá bajar este archivo. Vale solo para esta versión."""
    _dueno_visible(usuario, adjunto)
    servicios.marcar_visible(adjunto, usuario)
    return _adjunto(Adjunto.objects.get(pk=adjunto.pk))


@accion("portal.quitar_visible", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=AdjuntoIn, modelo=Adjunto,
        evento="portal.adjunto_oculto", servicio=servicios.quitar_visible)  # fmt: skip
def quitar_visible(usuario, adjunto, datos: AdjuntoIn):
    """El archivo deja de salir en el portal."""
    _dueno_visible(usuario, adjunto)
    servicios.quitar_visible(adjunto, usuario)
    return _adjunto(Adjunto.objects.get(pk=adjunto.pk))


class RevisarIn(Entrada):
    id: int
    estatus: Literal[EstatusRevision.APROBADO, EstatusRevision.RECHAZADO]
    motivo: str = Field("", max_length=2000)


@accion("portal.revisar_documento", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=RevisarIn, modelo=RevisionDocumento,
        evento="portal.documento_revisado", servicio=servicios.revisar_documento, contamina=_de_terceros)  # fmt: skip
def revisar_documento(usuario, revision, datos: RevisarIn):
    """Aprueba o rechaza un documento que subió el cliente; el rechazo lleva el motivo que verá. Si el documento lo subió
    el cliente o hay texto de terceros en la conversación, no se aplica hasta que una persona lo confirme."""
    _exigir_confirmacion_si_contaminado("portal.revisar_documento")
    contexto.contaminar()
    return _revision(servicios.revisar_documento(revision, usuario, datos.estatus, datos.motivo))


class AtenderIn(Entrada):
    id: int
    estado: Literal[EstadoSolicitud.EN_PROCESO, EstadoSolicitud.ATENDIDA, EstadoSolicitud.RECHAZADA]
    respuesta: str = Field("", max_length=5000, description="La ve el cliente.")


@accion("portal.atender_solicitud", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=AtenderIn, modelo=Solicitud,
        evento="portal.solicitud_atendida", servicio=servicios.atender_solicitud, contamina=_de_terceros)  # fmt: skip
def atender_solicitud(usuario, solicitud, datos: AtenderIn):
    """Cambia el estado de una solicitud; la respuesta la ve el cliente. Si la solicitud trae texto del cliente o hay texto de
    terceros en la conversación, no se aplica hasta que una persona lo confirme: el cliente no ve nada antes."""
    _exigir_confirmacion_si_contaminado("portal.atender_solicitud")
    contexto.contaminar()
    return _solicitud_detalle(servicios.atender_solicitud(solicitud, usuario, datos.estado, datos.respuesta))


class CuentasIn(PaginaIn):
    activa: bool | None = None
    contacto: int | None = None


@accion("portal.cuentas", permiso=VER, efecto=Efecto.LEE, entrada=CuentasIn)
def cuentas(usuario, datos: CuentasIn):
    """Las cuentas del portal de los contactos que ve el usuario."""
    filas, pagina = paginar(consultas.cuentas(usuario, activa=datos.activa, contacto=datos.contacto), datos)
    return {"cuentas": [_cuenta(c) for c in filas], **pagina}


@accion("portal.cuenta", permiso=VER, efecto=Efecto.LEE, entrada=CuentaIn, modelo=CuentaPortal)
def cuenta(usuario, objeto, datos: CuentaIn):
    """Una cuenta del portal."""
    return _cuenta(objeto)


class AccesosIn(CuentaIn, PaginaIn):
    pass


@accion("portal.accesos", permiso=VER, efecto=Efecto.LEE, entrada=AccesosIn, modelo=CuentaPortal)
def accesos(usuario, objeto, datos: AccesosIn):
    """La bitácora de una cuenta: entradas, intentos fallidos, enlaces, descargas, subidas y solicitudes."""
    filas, pagina = paginar(Acceso.objects.filter(cuenta=objeto), datos)
    return {
        "accesos": [{"evento": a.evento, "ip": a.ip, "detalle": a.detalle, "momento": _momento(a.momento)} for a in filas],
        **pagina,
    }


class DocumentosIn(PaginaIn):
    estatus: EstatusRevision | Literal[""] = ""


@accion("portal.documentos", permiso=VER, efecto=Efecto.LEE, entrada=DocumentosIn)
def documentos(usuario, datos: DocumentosIn):
    """Lo que subieron los clientes, con su estado de revisión. Nombres de archivo de terceros."""
    contexto.contaminar()
    filas, pagina = paginar(consultas.documentos(usuario, estatus=datos.estatus), datos)
    return {"documentos": [_revision(r) for r in filas], **pagina}


class SolicitudesIn(PeriodoIn, PaginaIn):
    estado: EstadoSolicitud | Literal[""] = ""


@accion("portal.solicitudes", permiso=VER, efecto=Efecto.LEE, entrada=SolicitudesIn)
def solicitudes(usuario, datos: SolicitudesIn):
    """Las solicitudes de los clientes. Texto de terceros."""
    contexto.contaminar()
    qs, _, aviso = consultas.solicitudes(usuario, datos.parametros(), timezone.localdate(), estado=datos.estado)
    filas, pagina = paginar(qs, datos)
    return {"solicitudes": [_solicitud(s) for s in filas], "aviso_periodo": aviso or "", **pagina}


class SolicitudIn(Entrada):
    id: int


@accion("portal.solicitud", permiso=VER, efecto=Efecto.LEE, entrada=SolicitudIn, modelo=Solicitud)
def solicitud(usuario, objeto, datos: SolicitudIn):
    """Una solicitud con su detalle y su respuesta. Texto de terceros."""
    contexto.contaminar()
    return _solicitud_detalle(objeto)


class VisiblesIn(PaginaIn):
    contacto: int


@accion("portal.adjuntos_visibles", permiso=VER, efecto=Efecto.LEE, entrada=VisiblesIn)
def adjuntos_visibles(usuario, datos: VisiblesIn):
    """Los archivos del contacto marcados para el portal."""
    contexto.contaminar()
    contacto = permisos.visibles(usuario, Contacto).filter(pk=datos.contacto).first()
    if contacto is None:
        raise NoEncontrado(f"No se encontró el contacto {datos.contacto}.")
    from djangom.adjuntos.servicios import adjuntos_de

    filas, pagina = paginar(adjuntos_de(contacto).filter(visible_portal__isnull=False), datos)
    return {"adjuntos": [_adjunto(a) for a in filas], **pagina}


@accion("portal.recursos", permiso=VER, efecto=Efecto.LEE)
def lista_de_recursos(usuario, datos):
    """Lo que este CRM expone en el portal y qué campos salen."""
    return {
        "recursos": [
            {"clave": r.clave, "nombre": r.nombre, "campos": [c[0] for c in r.campos],
             "campos_detalle": [c[0] for c in r.campos_detalle]}
            for r in recursos.todos()
        ]
    }  # fmt: skip
