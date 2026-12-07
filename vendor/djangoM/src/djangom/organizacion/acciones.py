"""Acciones de djangom.organizacion: lo que se hace en sus pantallas y en el selector, para que un agente lo haga igual."""

from django.contrib.auth import get_user_model
from pydantic import Field

from djangom import permisos
from djangom.acciones import Efecto, Entrada, PaginaIn, accion, paginar

from . import servicios
from .activa import activa, opciones_de
from .apps import MODULO
from .models import Membresia, Organizacion

VER = f"{MODULO}.ver"
ADMINISTRAR = f"{MODULO}.administrar"

SIN_ACCION = {
    "modelos_con_organizacion": "paso interno de organizacion.asignar_huerfanos",
    "usuario_por_id": "paso interno de organizacion.agregar_miembro",
}


def resumen(o: Organizacion) -> dict:
    return {"id": o.pk, "nombre": o.nombre, "razon_social": o.razon_social, "rfc": o.rfc, "activo": o.activo}


class ListadoIn(PaginaIn):
    inactivas: bool = Field(False, description="También las desactivadas.")


@accion("organizacion.listado", permiso=VER, efecto=Efecto.LEE, entrada=ListadoIn)
def listado(usuario, datos: ListadoIn):
    """Las organizaciones que el usuario ve, con la activa. `activa` null es «Todas»."""
    qs = permisos.visibles(usuario, Organizacion)
    if not datos.inactivas:
        qs = qs.filter(activo=True)
    filas, pagina = paginar(qs, datos)
    return {"activa": activa(), **pagina, "organizaciones": [resumen(o) for o in filas]}


class IdIn(Entrada):
    id: int


@accion("organizacion.detalle", permiso=VER, efecto=Efecto.LEE, entrada=IdIn, modelo=Organizacion)
def detalle(usuario, organizacion: Organizacion, datos: IdIn):
    """Sus datos fiscales y de emisor y sus miembros."""
    miembros = Membresia.objects.filter(organizacion=organizacion).select_related("usuario")
    return {
        **resumen(organizacion),
        "regimen": organizacion.regimen,
        "cp": organizacion.cp,
        "direccion": organizacion.direccion,
        "telefono": organizacion.telefono,
        "correo": organizacion.correo,
        "sitio": organizacion.sitio,
        "leyenda": organizacion.leyenda,
        "color": organizacion.color,
        "con_logo": bool(organizacion.logo),
        "prefijo_folios": organizacion.prefijo_folios,
        "extra": organizacion.extra,
        "miembros": [{"id": m.usuario_id, "usuario": m.usuario.get_username()} for m in miembros[:200]],
    }


class DatosIn(Entrada):
    razon_social: str | None = Field(None, max_length=300)
    rfc: str | None = Field(None, max_length=20, description="Se valida con la forma del SAT.")
    regimen: str | None = Field(None, max_length=3, description="Clave c_RegimenFiscal.")
    cp: str | None = Field(None, max_length=5)
    direccion: str | None = None
    telefono: str | None = Field(None, max_length=40)
    correo: str | None = Field(None, max_length=254)
    sitio: str | None = Field(None, max_length=200)
    logo: str | None = Field(None, description="data:image/png, jpeg o webp en base64.")
    leyenda: str | None = Field(None, max_length=300)
    color: str | None = Field(None, max_length=7, description="#rrggbb")
    prefijo_folios: str | None = Field(
        None, max_length=6, description="Vacío: series de siempre. Con prefijo: series propias de ahí en adelante."
    )
    extra: dict | None = None


def _datos(entrada) -> dict:
    """Solo lo que vino; un null explícito deja el campo vacío."""
    vacios = {"extra": {}}
    return {
        campo: vacios.get(campo, "") if getattr(entrada, campo) is None else getattr(entrada, campo)
        for campo in entrada.model_fields_set
        if campo != "id"
    }


class CrearIn(DatosIn):
    nombre: str = Field(min_length=1, max_length=120)


@accion("organizacion.crear", permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, entrada=CrearIn,
        evento="organizacion.creada", servicio=servicios.crear)  # fmt: skip
def crear(usuario, datos: CrearIn):
    """Da de alta una razón social; quien la crea queda de miembro."""
    return resumen(servicios.crear(usuario, _datos(datos)))


class EditarIn(DatosIn):
    id: int
    nombre: str | None = Field(None, min_length=1, max_length=120)


@accion("organizacion.editar", permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, entrada=EditarIn, modelo=Organizacion,
        evento="organizacion.editada", servicio=servicios.editar)  # fmt: skip
def editar(usuario, organizacion: Organizacion, datos: EditarIn):
    """Cambia los campos que vienen."""
    return resumen(servicios.editar(organizacion, usuario, _datos(datos)))


@accion("organizacion.desactivar", permiso=ADMINISTRAR, efecto=Efecto.DESTRUCTIVA, entrada=IdIn, modelo=Organizacion,
        evento="organizacion.desactivada", servicio=servicios.desactivar)  # fmt: skip
def desactivar(usuario, organizacion: Organizacion, datos: IdIn):
    """Deja de ofrecerse y de aceptar documentos nuevos; sus documentos siguen ahí."""
    return resumen(servicios.desactivar(organizacion, usuario))


@accion("organizacion.reactivar", permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, entrada=IdIn, modelo=Organizacion,
        evento="organizacion.reactivada", servicio=servicios.reactivar)  # fmt: skip
def reactivar(usuario, organizacion: Organizacion, datos: IdIn):
    """Vuelve a ofrecerse y a aceptar documentos."""
    return resumen(servicios.reactivar(organizacion, usuario))


class MiembroIn(Entrada):
    id: int
    usuario: int = Field(description="Id del usuario.")


@accion("organizacion.agregar_miembro", permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, entrada=MiembroIn,
        modelo=Organizacion, evento="organizacion.miembro_agregado", servicio=servicios.agregar_miembro)  # fmt: skip
def agregar_miembro(usuario, organizacion: Organizacion, datos: MiembroIn):
    """Le da acceso a un usuario. Solo quien pertenece a la organización da acceso a ella."""
    servicios.agregar_miembro(organizacion, usuario, servicios.usuario_por_id(datos.usuario))
    return {"organizacion": organizacion.pk, "usuario": datos.usuario}


@accion("organizacion.quitar_miembro", permiso=ADMINISTRAR, efecto=Efecto.DESTRUCTIVA, entrada=MiembroIn,
        modelo=Organizacion, evento="organizacion.miembro_quitado", servicio=servicios.quitar_miembro)  # fmt: skip
def quitar_miembro(usuario, organizacion: Organizacion, datos: MiembroIn):
    """Le quita el acceso. Lo que capturó sigue en la organización."""
    miembro = get_user_model()._default_manager.filter(pk=datos.usuario).first()
    if miembro is not None:
        servicios.quitar_miembro(organizacion, usuario, miembro)
    return {"organizacion": organizacion.pk, "usuario": datos.usuario}


class ElegirIn(Entrada):
    id: int | None = Field(description="La organización con la que se trabaja; null es «Todas».")


@accion("organizacion.elegir", permiso=VER, efecto=Efecto.ESCRIBE, entrada=ElegirIn, evento="organizacion.elegida",
        servicio=servicios.elegir)  # fmt: skip
def elegir(usuario, datos: ElegirIn):
    """Elige la organización activa: de aquí en adelante las listas y saldos se acotan a ella y los documentos nuevos la
    llevan. Un agente la conserva por credencial; una persona, por sesión."""
    return {"activa": servicios.elegir(usuario, datos.id), "opciones": [resumen(o) for o in opciones_de(usuario)]}


class AsignarIn(Entrada):
    id: int = Field(description="La organización que recibe los documentos sin ninguna.")


@accion("organizacion.asignar_huerfanos", permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, entrada=AsignarIn,
        modelo=Organizacion, evento="organizacion.huerfanos_asignados", servicio=servicios.asignar_huerfanos)  # fmt: skip
def asignar_huerfanos(usuario, organizacion: Organizacion, datos: AsignarIn):
    """Pone esta organización a todo documento que no tiene ninguna. Devuelve cuántas filas por modelo y, en `omitidos`,
    los ids que se quedaron sin organización porque su CFDI ya vive en otro documento de ella."""
    return {"organizacion": organizacion.pk, **servicios.asignar_huerfanos(organizacion, usuario)}
