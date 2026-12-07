"""Acciones de contactos: lo que una persona hace en el listado, el detalle, el formulario y la fusión, para que un
agente lo haga igual (docs/plataforma.md, «Contratos → acciones»).

Escritura: crear, actualizar, archivar, reactivar, direcciones, personas de contacto y teléfonos (agregar, actualizar,
quitar) y
fusionar duplicados, cada una con el servicio que cubre. Las vistas las llaman por `acciones.ejecutar` y siguen usando
sus formularios para pintar y validar. Los datos fiscales (RFC, régimen, CP y uso del CFDI contra los catálogos del
SAT) los revisa `Contacto.clean` dentro del servicio, el mismo camino del formulario. Aquí se repiten las reglas del
formulario que un agente se saltaría (responsable elegible, aviso de posibles duplicados hasta confirmar `es_otro`),
con las funciones de forms.py para que digan lo mismo.

Lectura: lista (los filtros del listado), detalle con direcciones y personas, buscar (el autocompletar), duplicados,
etiquetas y responsables. Las pestañas del detalle que pintan otros módulos (`secciones`, actividades, documentos) y
el historial (djangom.auditoria) no son de aquí.
"""

from typing import Literal

from django.core.exceptions import ValidationError
from pydantic import Field, model_validator

from djangom import permisos
from djangom.acciones import Efecto, Entrada, PaginaIn, accion, paginar

from . import consultas, servicios
from .apps import MODULO
from .forms import (
    CAMPOS_DE_IDENTIDAD,
    DUPLICADOS_VISIBLES,
    aviso_de_duplicados,
    duplicados_para_aviso,
    nombre_de_usuario,
    responsables_elegibles,
)
from .models import Contacto, Direccion, Etiqueta, PersonaDeContacto, TelefonoDeContacto

VER = f"{MODULO}.ver"
EDITAR = f"{MODULO}.editar"
ADMINISTRAR = f"{MODULO}.administrar"
# Tope de cualquier lista que devuelve una lectura: un agente afina los filtros para ver lo demás.
TOPE = 200

SIN_ACCION = {
    "etiquetas_de": "la usan contactos.crear y contactos.actualizar (campo `etiquetas` por nombre); la lista de "
    "etiquetas la da contactos.etiquetas",
    "nombre_base": "función pura de comparación de nombres: la usa contactos.duplicados",
}


def _usuario(usuario) -> dict | None:
    return None if usuario is None else {"id": usuario.pk, "nombre": nombre_de_usuario(usuario)}


def resumen(contacto: Contacto) -> dict:
    """Un contacto como lo pinta la fila del listado (_resultados.html y el JSON de vistas.listado)."""
    return {
        "id": contacto.pk,
        "nombre": contacto.nombre,
        "nombre_comercial": contacto.nombre_comercial,
        "tipo": contacto.tipo,
        "es_cliente": contacto.es_cliente,
        "es_proveedor": contacto.es_proveedor,
        "rfc": contacto.rfc,
        "telefono": contacto.telefono_legible,
        "correo": contacto.correo,
        "activo": contacto.activo,
        "responsable": _usuario(contacto.responsable),
        "etiquetas": [e.nombre for e in contacto.etiquetas.all()],
    }


def _direccion(d: Direccion) -> dict:
    return {
        "id": d.pk,
        **{campo: getattr(d, campo) for campo in servicios.CAMPOS_DIRECCION},
        "tipo_texto": d.get_tipo_display(),
        "texto": d.texto,
    }


def _persona(p: PersonaDeContacto) -> dict:
    return {
        "id": p.pk,
        "nombre": p.nombre,
        "puesto": p.puesto,
        "correo": p.correo,
        "telefono": p.telefono_legible,
        "principal": p.principal,
    }


def _telefono(t: TelefonoDeContacto) -> dict:
    return {
        "id": t.pk,
        "numero": t.numero,
        "legible": t.telefono_legible,
        "etiqueta": t.etiqueta,
        "whatsapp": t.whatsapp,
        "principal": t.principal,
    }


def _responsable(pk: int | None, actual_id: int | None = None):
    """El usuario al que se asigna: uno activo o el que ya era responsable, como en el selector del formulario."""
    if pk is None:
        return None
    elegido = responsables_elegibles(actual_id).filter(pk=pk).first()
    if elegido is None:
        raise ValidationError({"responsable": "Ese responsable no existe o ya no está activo."})
    return elegido


def _revisar_duplicados(usuario, datos: dict, excluir) -> None:
    """El aviso del formulario: con posibles duplicados no se guarda hasta confirmar `es_otro`. El mensaje dice
    cuáles son, porque un agente no ve la lista de la pantalla."""
    if not (datos.get("nombre") or "").strip():
        return
    encontrados = duplicados_para_aviso(datos, excluir=excluir, usuario=usuario)
    if encontrados:
        cuales = "; ".join(
            f"«{d.contacto}» (#{d.contacto.pk}, {d.texto_motivos})" for d in encontrados[:DUPLICADOS_VISIBLES]
        )
        raise ValidationError(
            {"es_otro": f"{aviso_de_duplicados(len(encontrados))} {cuales}. Si es otro, repite con es_otro."}
        )


def _del_contacto(usuario, modelo, pk: int):
    """Una dirección o persona de un contacto que el usuario ve; si no, «no encontrado»: el alcance lo hereda del
    contacto (ContactosConfig.ready)."""
    return permisos.obtener(usuario, modelo.objects.select_related("contacto"), pk=pk)


class DatosIn(Entrada):
    tipo: Literal["empresa", "persona"] = Field(
        "empresa", description="empresa (persona moral, RFC de 12) o persona (persona física, RFC de 13)."
    )
    nombre: str = Field("", max_length=200)
    nombre_comercial: str = Field("", max_length=200)
    es_cliente: bool = True
    es_proveedor: bool = False
    rfc: str = Field("", max_length=20, description="Con o sin guiones; se guarda normalizado.")
    razon_social: str = Field("", max_length=300)
    regimen_fiscal: str = Field("", description="Clave del SAT (601, 612…); con un RFC no genérico es obligatoria.")
    cp_fiscal: str = Field("", description="Código postal del domicilio fiscal; con un RFC no genérico, obligatorio.")
    uso_cfdi: str = Field("", description="Clave del SAT (G03, S01…), permitida para el régimen.")
    correo: str = ""
    telefono: str = Field("", max_length=40)
    sitio: str = Field("", max_length=200)
    notas: str = ""
    responsable: int | None = Field(None, description="Id de contactos.responsables; null, sin responsable.")
    etiquetas: list[str] = Field(default_factory=list, description="Nombres; uno nuevo crea la etiqueta.")
    es_otro: bool = Field(False, description="Confirma que no es ninguno de los posibles duplicados que se avisaron.")


class CrearIn(DatosIn):
    """Sin `responsable`, el contacto queda a nombre de quien lo da de alta (como el formulario)."""

    nombre: str = Field(min_length=1, max_length=200)


@accion("contactos.crear", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=CrearIn, evento="contactos.creado",
        servicio=servicios.crear)  # fmt: skip
def crear(usuario, datos: CrearIn):
    """Da de alta un contacto con sus etiquetas. Los datos fiscales se validan contra el SAT; si se parece a uno que
    ya existe, avisa cuáles y pide repetir con `es_otro`."""
    campos = {campo: getattr(datos, campo) for campo in servicios.CAMPOS}
    pk = datos.responsable if "responsable" in datos.model_fields_set else usuario.pk
    campos["responsable"] = _responsable(pk)
    if not datos.es_otro:
        _revisar_duplicados(usuario, campos, excluir=None)
    return servicios.crear(usuario, campos, datos.etiquetas)


class ActualizarIn(DatosIn):
    """Solo cambian los campos que vienen; `etiquetas` deja exactamente esas y `responsable: null` lo quita."""

    id: int


@accion("contactos.actualizar", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=ActualizarIn, modelo=Contacto,
        evento="contactos.actualizado", servicio=servicios.actualizar)  # fmt: skip
def actualizar(usuario, contacto: Contacto, datos: ActualizarIn):
    """Cambia los datos de un contacto. Si cambia su nombre, correo o teléfono y se parece a otro, avisa como el
    formulario."""
    campos = {campo: getattr(datos, campo) for campo in datos.model_fields_set - {"id", "etiquetas", "es_otro"}}
    if "responsable" in campos:
        campos["responsable"] = _responsable(campos["responsable"], contacto.responsable_id)
    cambian = any(c in campos and campos[c] != getattr(contacto, c) for c in CAMPOS_DE_IDENTIDAD)
    if cambian and not datos.es_otro:
        actuales = {campo: getattr(contacto, campo) for campo in servicios.CAMPOS}
        _revisar_duplicados(usuario, {**actuales, **campos}, excluir=contacto.pk)
    etiquetas = datos.etiquetas if "etiquetas" in datos.model_fields_set else None
    return servicios.actualizar(contacto, usuario, campos, etiquetas)


class NotaIn(Entrada):
    id: int
    nota: str = Field("", max_length=500)


@accion("contactos.archivar", permiso=EDITAR, efecto=Efecto.DESTRUCTIVA, entrada=NotaIn, modelo=Contacto,
        evento="contactos.archivado", servicio=servicios.archivar)  # fmt: skip
def archivar(usuario, contacto: Contacto, datos: NotaIn):
    """Saca al contacto de las listas sin borrarlo: su historia (ventas, pagos) sigue apuntando a él."""
    return servicios.archivar(contacto, usuario, datos.nota)


@accion("contactos.reactivar", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=NotaIn, modelo=Contacto,
        evento="contactos.reactivado", servicio=servicios.reactivar)  # fmt: skip
def reactivar(usuario, contacto: Contacto, datos: NotaIn):
    """Devuelve a las listas un contacto archivado."""
    return servicios.reactivar(contacto, usuario, datos.nota)


class DireccionIn(Entrada):
    tipo: Literal["fiscal", "entrega", "otra"] = "entrega"
    calle: str = Field("", max_length=200)
    numero_exterior: str = Field("", max_length=30)
    numero_interior: str = Field("", max_length=30)
    colonia: str = Field("", max_length=120)
    municipio: str = Field("", max_length=120)
    estado: str = Field("", description="Clave de la entidad (JAL, CMX…), obligatoria en México; vacía en otro país.")
    cp: str = Field("", max_length=10)
    pais: str = Field("MEX", max_length=3, description="Clave de tres letras: MEX, USA, CAN…")
    principal: bool = Field(False, description="La principal de su tipo; la primera de un tipo lo es sola.")


class AgregarDireccionIn(DireccionIn):
    contacto: int


@accion("contactos.agregar_direccion", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=AgregarDireccionIn,
        modelo=Contacto, pk="contacto", evento="contactos.direccion_agregada",
        servicio=servicios.agregar_direccion)  # fmt: skip
def agregar_direccion(usuario, contacto: Contacto, datos: AgregarDireccionIn):
    """Agrega una dirección fiscal, de entrega u otra. En México pide estado y un código postal válido."""
    return servicios.agregar_direccion(contacto, usuario, datos.model_dump(exclude={"contacto"}))


class ActualizarDireccionIn(DireccionIn):
    """Solo cambian los campos que vienen."""

    id: int


@accion("contactos.actualizar_direccion", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=ActualizarDireccionIn,
        evento="contactos.direccion_actualizada", servicio=servicios.actualizar_direccion)  # fmt: skip
def actualizar_direccion(usuario, datos: ActualizarDireccionIn):
    """Cambia una dirección de un contacto que el usuario ve."""
    direccion = _del_contacto(usuario, Direccion, datos.id)
    campos = {campo: getattr(datos, campo) for campo in datos.model_fields_set - {"id"}}
    return servicios.actualizar_direccion(direccion, usuario, campos)


class QuitarIn(Entrada):
    id: int


@accion("contactos.quitar_direccion", permiso=EDITAR, efecto=Efecto.DESTRUCTIVA, entrada=QuitarIn,
        evento="contactos.direccion_quitada", servicio=servicios.quitar_direccion)  # fmt: skip
def quitar_direccion(usuario, datos: QuitarIn):
    """Borra una dirección (no si otro módulo la usa). Si era la principal, la siguiente de su tipo toma su lugar.
    Devuelve el contacto."""
    direccion = _del_contacto(usuario, Direccion, datos.id)
    servicios.quitar_direccion(direccion, usuario)
    return direccion.contacto


class PersonaIn(Entrada):
    nombre: str = Field("", max_length=160)
    puesto: str = Field("", max_length=120)
    correo: str = ""
    telefono: str = Field("", max_length=40)
    principal: bool = Field(False, description="La principal del contacto; la primera lo es sola.")


class AgregarPersonaIn(PersonaIn):
    """Solo una empresa lleva personas de contacto."""

    contacto: int
    nombre: str = Field(min_length=1, max_length=160)


@accion("contactos.agregar_persona", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=AgregarPersonaIn,
        modelo=Contacto, pk="contacto", evento="contactos.persona_agregada",
        servicio=servicios.agregar_persona)  # fmt: skip
def agregar_persona(usuario, contacto: Contacto, datos: AgregarPersonaIn):
    """Agrega una persona de contacto a una empresa."""
    return servicios.agregar_persona(contacto, usuario, datos.model_dump(exclude={"contacto"}))


class ActualizarPersonaIn(PersonaIn):
    """Solo cambian los campos que vienen."""

    id: int


@accion("contactos.actualizar_persona", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=ActualizarPersonaIn,
        evento="contactos.persona_actualizada", servicio=servicios.actualizar_persona)  # fmt: skip
def actualizar_persona(usuario, datos: ActualizarPersonaIn):
    """Cambia una persona de contacto de un contacto que el usuario ve."""
    persona = _del_contacto(usuario, PersonaDeContacto, datos.id)
    campos = {campo: getattr(datos, campo) for campo in datos.model_fields_set - {"id"}}
    return servicios.actualizar_persona(persona, usuario, campos)


@accion("contactos.quitar_persona", permiso=EDITAR, efecto=Efecto.DESTRUCTIVA, entrada=QuitarIn,
        evento="contactos.persona_quitada", servicio=servicios.quitar_persona)  # fmt: skip
def quitar_persona(usuario, datos: QuitarIn):
    """Borra una persona de contacto (no si otro módulo la usa). Si era la principal, la siguiente toma su lugar.
    Devuelve el contacto."""
    persona = _del_contacto(usuario, PersonaDeContacto, datos.id)
    servicios.quitar_persona(persona, usuario)
    return persona.contacto


class TelefonoIn(Entrada):
    numero: str = Field("", max_length=40, description="Con o sin lada y espacios; se guarda con código de país.")
    etiqueta: str = Field("", max_length=40, description="Celular, oficina, conmutador…")
    whatsapp: bool = True
    principal: bool = Field(False, description="El que se copia al contacto; el primero lo es solo.")


class AgregarTelefonoIn(TelefonoIn):
    contacto: int
    numero: str = Field(min_length=1, max_length=40)


@accion("contactos.agregar_telefono", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=AgregarTelefonoIn,
        modelo=Contacto, pk="contacto", evento="contactos.telefono_agregado",
        servicio=servicios.agregar_telefono)  # fmt: skip
def agregar_telefono(usuario, contacto: Contacto, datos: AgregarTelefonoIn):
    """Agrega un número al contacto. El principal es el que muestra el contacto como su teléfono."""
    return servicios.agregar_telefono(contacto, usuario, datos.model_dump(exclude={"contacto"}))


class ActualizarTelefonoIn(TelefonoIn):
    """Solo cambian los campos que vienen."""

    id: int


@accion("contactos.actualizar_telefono", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=ActualizarTelefonoIn,
        evento="contactos.telefono_actualizado", servicio=servicios.actualizar_telefono)  # fmt: skip
def actualizar_telefono(usuario, datos: ActualizarTelefonoIn):
    """Cambia un teléfono de un contacto que el usuario ve; con `principal`, pasa a ser el del contacto."""
    telefono = _del_contacto(usuario, TelefonoDeContacto, datos.id)
    campos = {campo: getattr(datos, campo) for campo in datos.model_fields_set - {"id"}}
    return servicios.actualizar_telefono(telefono, usuario, campos)


@accion("contactos.quitar_telefono", permiso=EDITAR, efecto=Efecto.DESTRUCTIVA, entrada=QuitarIn,
        evento="contactos.telefono_quitado", servicio=servicios.quitar_telefono)  # fmt: skip
def quitar_telefono(usuario, datos: QuitarIn):
    """Borra un teléfono. Si era el principal, el siguiente toma su lugar. Devuelve el contacto."""
    telefono = _del_contacto(usuario, TelefonoDeContacto, datos.id)
    servicios.quitar_telefono(telefono, usuario)
    return telefono.contacto


class FusionarIn(Entrada):
    id: int = Field(description="El contacto que se conserva.")
    eliminar: int = Field(description="El duplicado: se junta en el que se conserva y se borra.")
    nota: str = Field("", max_length=500)


@accion("contactos.fusionar", permiso=ADMINISTRAR, efecto=Efecto.DESTRUCTIVA, entrada=FusionarIn, modelo=Contacto,
        evento="contactos.fusionado", servicio=servicios.fusionar)  # fmt: skip
def fusionar(usuario, contacto: Contacto, datos: FusionarIn):
    """Junta un duplicado en este contacto: direcciones, personas, etiquetas y lo que otros módulos le cuelgan pasan
    al que se conserva, lo vacío se completa con lo del duplicado y el duplicado se borra. Devuelve el contacto, el
    eliminado y cuánto se movió."""
    duplicado = permisos.obtener(usuario, Contacto, pk=datos.eliminar)
    eliminado = {"id": duplicado.pk, "texto": str(duplicado)}
    resultado = servicios.fusionar(contacto, duplicado, usuario, datos.nota)
    return {
        "contacto": resultado.contacto,
        "eliminado": eliminado,
        "movidos": resultado.movidos,
        "total": resultado.total,
    }


class ListaIn(PaginaIn):
    q: str = Field("", max_length=120, description="Nombre, razón social, RFC, correo, personas o teléfono.")
    tipo: Literal["empresa", "persona"] | None = None
    rol: Literal["cliente", "proveedor"] | None = None
    etiqueta: int | None = Field(None, description="Id de contactos.etiquetas.")
    responsable: Literal["yo", "sin"] | int | None = Field(None, description="«yo», «sin» o el id de una persona.")
    estado: Literal["activos", "archivados", "todos"] = "activos"


@accion("contactos.lista", permiso=VER, efecto=Efecto.LEE, entrada=ListaIn, version=2)
def lista(usuario, datos: ListaIn):
    """El listado con sus filtros, ordenado por nombre; la página (`total`, `siguiente`, `ocultas`)."""
    filtros = {
        "q": datos.q.strip(),
        "tipo": datos.tipo or "",
        "rol": datos.rol or "",
        "etiqueta": datos.etiqueta,
        "responsable": datos.responsable or "",
        "estado": datos.estado,
    }
    qs = consultas.listar(usuario, filtros)
    filas, pagina = paginar(qs, datos)
    return {
        "filtros": filtros,
        **pagina,
        "contactos": [resumen(c) for c in filas],
    }


class DetalleIn(Entrada):
    id: int


@accion("contactos.detalle", permiso=VER, efecto=Efecto.LEE, entrada=DetalleIn, modelo=Contacto)
def detalle(usuario, contacto: Contacto, datos: DetalleIn):
    """Un contacto con sus datos fiscales, direcciones, personas de contacto y teléfonos. El historial es de djangom.auditoria."""
    return {
        **resumen(contacto),
        "razon_social": contacto.razon_social,
        "regimen_fiscal": contacto.regimen_fiscal,
        "regimen_fiscal_texto": contacto.get_regimen_fiscal_display() if contacto.regimen_fiscal else "",
        "cp_fiscal": contacto.cp_fiscal,
        "uso_cfdi": contacto.uso_cfdi,
        "uso_cfdi_texto": contacto.get_uso_cfdi_display() if contacto.uso_cfdi else "",
        "datos_fiscales_completos": contacto.datos_fiscales_completos,
        "sitio": contacto.sitio,
        "notas": contacto.notas,
        "extra": contacto.extra,
        "creado": contacto.creado.isoformat(),
        "actualizado": contacto.actualizado.isoformat(),
        "direcciones": [_direccion(d) for d in contacto.direcciones.all()],
        "personas": [_persona(p) for p in contacto.personas.all()],
        "telefonos": [_telefono(t) for t in contacto.telefonos.all()],
    }


class BuscarIn(Entrada):
    q: str = Field(max_length=120)
    tipo: Literal["cliente", "proveedor"] | None = None


@accion("contactos.buscar", permiso=VER, efecto=Efecto.LEE, entrada=BuscarIn)
def buscar(usuario, datos: BuscarIn):
    """El autocompletar: activos que el usuario ve, por nombre, RFC, correo, personas o teléfono; `tipo` deja solo
    clientes o proveedores. Hasta 20; `mas` dice si hay otros."""
    q = datos.q.strip()
    if not q:
        return {"resultados": [], "mas": False}
    encontrados, mas = consultas.buscar_activos(usuario, q, datos.tipo or "")
    resultados = [
        {"id": c.pk, "nombre": c.nombre, "detalle": " · ".join(filter(None, [c.nombre_comercial, c.rfc]))}
        for c in encontrados
    ]
    return {"resultados": resultados, "mas": mas}


class DuplicadosIn(Entrada):
    """Con `id`, los posibles duplicados de ese contacto (la pantalla de fusionar); sin él, los de unos datos que se
    van a capturar (el aviso del formulario)."""

    id: int | None = None
    tipo: Literal["empresa", "persona"] = "empresa"
    nombre: str = Field("", max_length=200)
    nombre_comercial: str = Field("", max_length=200)
    razon_social: str = Field("", max_length=300)
    rfc: str = Field("", max_length=20)
    telefono: str = Field("", max_length=40)
    correo: str = ""

    @model_validator(mode="after")
    def _id_o_datos(self):
        if self.id is not None and self.model_fields_set - {"id"}:
            raise ValueError("Pide por `id` o por datos, no los dos.")
        return self


@accion("contactos.duplicados", permiso=EDITAR, efecto=Efecto.LEE, entrada=DuplicadosIn,
        servicio=servicios.posibles_duplicados)  # fmt: skip
def duplicados(usuario, datos: DuplicadosIn):
    """Contactos que podrían ser el mismo (por RFC, nombre, teléfono o correo), entre los que el usuario ve, con sus
    motivos; primero los del mismo RFC y nombre."""
    if datos.id is not None:
        contacto = permisos.obtener(usuario, Contacto, pk=datos.id)
        encontrados = servicios.posibles_duplicados(
            consultas.datos_para_duplicados(contacto), excluir=contacto, usuario=usuario
        )
    else:
        encontrados = servicios.posibles_duplicados(datos.model_dump(exclude={"id"}), usuario=usuario)
    return {"duplicados": [{**resumen(d.contacto), "motivos": d.motivos} for d in encontrados]}


class EtiquetasIn(PaginaIn):
    limite: int = Field(TOPE, ge=1, le=TOPE)


@accion("contactos.etiquetas", permiso=VER, efecto=Efecto.LEE, entrada=EtiquetasIn, version=2)
def etiquetas(usuario, datos: EtiquetasIn):
    """Las etiquetas de este CRM (el filtro del listado y las casillas del formulario)."""
    filas, pagina = paginar(Etiqueta.objects.all(), datos)
    return {"etiquetas": [{"id": e.pk, "nombre": e.nombre, "tono": e.tono} for e in filas], **pagina}


class ResponsablesIn(PaginaIn):
    limite: int = Field(TOPE, ge=1, le=TOPE)


@accion("contactos.responsables", permiso=EDITAR, efecto=Efecto.LEE, entrada=ResponsablesIn, version=2)
def responsables(usuario, datos: ResponsablesIn):
    """A quién se le puede asignar un contacto (el selector «Responsable» del formulario): los usuarios activos."""
    filas, pagina = paginar(responsables_elegibles(), datos)
    return {"responsables": [_usuario(u) for u in filas], **pagina}
