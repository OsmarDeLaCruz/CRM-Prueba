"""Acciones de proyectos: todo lo que hace el módulo, para una persona y para un agente (docs/acciones-por-modulo.md).

Escritura: proyecto (crear, editar, cambiar_estado), paquete (paquete_crear, paquete_editar, paquete_cancelar), horas
(horas_registrar, horas_corregir, horas_anular) y revisar_avisos. Lectura: listado, detalle, estados, personas, saldo,
por_agotarse, horas, horas_detalle, horas_por y exportar_horas. Las tareas de un proyecto son `actividades.*` con
`objeto="djangom_proyectos.proyecto:<pk>"`.

Cambiar un proyecto pide `editar` si lo tiene a cargo y `administrar` si no: un miembro carga horas, no lo reconfigura.
Los paquetes piden `administrar`: lo contratado no lo decide quien consume.
"""

import base64
from datetime import date
from decimal import Decimal
from typing import Literal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db.models import Model
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from pydantic import Field

from djangom import permisos
from djangom.acciones import Efecto, Entrada, PaginaIn, PeriodoIn, accion, paginar
from djangom.auditoria import historial
from djangom.contactos.models import Contacto
from djangom.exportar import DependenciaFaltante, generar_excel
from djangom.periodo.entrada import periodo_a_json

from . import consultas, servicios
from .apps import MODULO
from .models import PaqueteHoras, Proyecto, RegistroHoras, estados, estados_cerrados

VER = f"{MODULO}.ver"
EDITAR = f"{MODULO}.editar"
ADMINISTRAR = f"{MODULO}.administrar"
TOPE = 200

SIN_ACCION = {
    "estados_cerrados": "catálogo de models.py; lo devuelve proyectos.estados",
    "puede_cargar_a_otros": "regla interna de horas_registrar",
    "revisar_aviso": "lo corre cada escritura; revisar_avisos es la acción que repasa todos",
}


def permiso_de_proyecto(usuario, proyecto, datos) -> str:
    """Editar basta sobre lo que tiene a cargo; sin objeto (el mínimo del catálogo), editar."""
    if proyecto is None or proyecto.responsable_id == usuario.pk:
        return EDITAR
    return ADMINISTRAR


def _persona(usuario) -> dict | None:
    return None if usuario is None else {"id": usuario.pk, "nombre": consultas.nombre_de(usuario)}


def resumen_saldo(s) -> dict:
    """El saldo como lo pinta la UI: ver las reglas en saldos.py."""
    return {
        "al": s.al, "contratadas": s.contratadas, "consumidas": s.consumidas, "disponibles": s.disponibles,
        "vencidas": s.vencidas, "excedidas": s.excedidas, "antes_de_contratar": s.antes_de_contratar,
        "por_iniciar": s.por_iniciar, "saldo": s.saldo, "porcentaje": s.porcentaje, "tono": s.tono, "estado": s.estado,
        "por_agotarse": s.por_agotarse, "paquetes": list(s.paquetes),
    }  # fmt: skip


def resumen_proyecto(p: Proyecto, saldo=None) -> dict:
    fila = {
        "id": p.pk, "nombre": p.nombre, "contacto": {"id": p.contacto_id, "nombre": p.contacto.nombre},
        "responsable": _persona(p.responsable), "estado": p.estado, "estado_texto": p.get_estado_display(),
        "cerrado": p.cerrado, "inicio": p.inicio, "fin": p.fin,
    }  # fmt: skip
    return {**fila, "saldo": resumen_saldo(saldo)} if saldo is not None else fila


def resumen_horas(r: RegistroHoras) -> dict:
    return {
        "id": r.pk, "proyecto": {"id": r.proyecto_id, "nombre": r.proyecto.nombre}, "persona": _persona(r.usuario),
        "fecha": r.fecha, "horas": r.horas, "descripcion": r.descripcion, "facturable": r.facturable,
        "anulado": r.anulado,
    }  # fmt: skip


def _bitacora(objeto) -> list[dict]:
    return [
        {"fecha": r.fecha, "quien": r.quien, "evento": r.evento, "cambios": r.cambios, "nota": r.nota}
        for r in historial(objeto)[:TOPE]
    ]


def _visible(usuario, modelo: type[Model], pk: int):
    """Una FK de la entrada: lo ajeno o lo que no existe responde «no encontrado» aunque la acción no lo busque."""
    return permisos.obtener(usuario, modelo, pk=pk)


def _usuario_de(pk: int | None, campo: str):
    if pk is None:
        return None
    try:
        return get_object_or_404(get_user_model(), pk=pk, is_active=True)
    except Http404:
        raise ValidationError({campo: "Esa persona no existe o está inactiva."}) from None


def _usuarios_de(pks: list[int] | None, campo: str):
    return None if pks is None else [_usuario_de(pk, campo) for pk in pks]


class CrearIn(Entrada):
    contacto: int
    nombre: str = Field(min_length=1, max_length=200)
    responsable: int | None = Field(None, description="Id de proyectos.personas; si no viene, quien lo da de alta.")
    miembros: list[int] = Field(default_factory=list, description="Ids de proyectos.personas que le cargan horas.")
    estado: str | None = Field(None, description="Uno de proyectos.estados; sin él, el inicial.")
    inicio: date | None = None
    fin: date | None = None
    extra: dict = Field(default_factory=dict)


@accion("proyectos.crear", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=CrearIn, evento="proyectos.creado",
        servicio=servicios.crear_proyecto)  # fmt: skip
def crear(usuario, datos: CrearIn):
    """Da de alta un proyecto de un contacto que el usuario ve."""
    responsable = _usuario_de(datos.responsable, "responsable") if "responsable" in datos.model_fields_set else usuario
    return servicios.crear_proyecto(
        usuario, _visible(usuario, Contacto, datos.contacto), datos.nombre, responsable=responsable,
        estado=datos.estado, inicio=datos.inicio, fin=datos.fin, extra=datos.extra,
        miembros=_usuarios_de(datos.miembros, "miembros"),
    )  # fmt: skip


class EditarIn(Entrada):
    id: int
    contacto: int | None = None
    nombre: str | None = Field(None, min_length=1, max_length=200)
    responsable: int | None = None
    miembros: list[int] | None = Field(None, description="La lista completa; si no viene, no cambia.")
    inicio: date | None = None
    fin: date | None = None
    extra: dict | None = None


@accion("proyectos.editar", permiso=permiso_de_proyecto, efecto=Efecto.ESCRIBE, entrada=EditarIn, modelo=Proyecto,
        evento="proyectos.editado", servicio=servicios.editar_proyecto)  # fmt: skip
def editar(usuario, proyecto: Proyecto, datos: EditarIn):
    """Cambia lo que venga; lo que no viene no cambia. `responsable: null` lo deja sin responsable."""
    campos = {c: getattr(datos, c) for c in ("nombre", "inicio", "fin", "extra") if c in datos.model_fields_set}
    if datos.contacto is not None:
        campos["contacto"] = _visible(usuario, Contacto, datos.contacto)
    if "responsable" in datos.model_fields_set:
        campos["responsable"] = _usuario_de(datos.responsable, "responsable")
    return servicios.editar_proyecto(proyecto, usuario, campos, _usuarios_de(datos.miembros, "miembros"))


class EstadoIn(Entrada):
    id: int
    estado: str = Field(description="Uno de proyectos.estados.")
    nota: str = ""


@accion("proyectos.cambiar_estado", permiso=permiso_de_proyecto, efecto=Efecto.ESCRIBE, entrada=EstadoIn,
        modelo=Proyecto, evento="proyectos.estado_cambiado", servicio=servicios.cambiar_estado)  # fmt: skip
def cambiar_estado(usuario, proyecto: Proyecto, datos: EstadoIn):
    """Mueve el proyecto a otro estado. En un estado cerrado no se registran ni corrigen horas."""
    return servicios.cambiar_estado(proyecto, usuario, datos.estado, datos.nota)


class PaqueteCrearIn(Entrada):
    proyecto: int
    horas: Decimal
    inicio: date | None = Field(None, description="Desde cuándo vale; sin él, hoy.")
    vence: date | None = Field(None, description="Hasta cuándo vale, inclusive; sin él, no caduca.")
    notas: str = ""


@accion("proyectos.paquete_crear", permiso=ADMINISTRAR, efecto=Efecto.ESCRIBE, entrada=PaqueteCrearIn, modelo=Proyecto,
        pk="proyecto", evento="proyectos.paquete_creado", servicio=servicios.crear_paquete)  # fmt: skip
def paquete_crear(usuario, proyecto: Proyecto, datos: PaqueteCrearIn):
    """Agrega horas contratadas a un proyecto. No registra ningún cobro."""
    return servicios.crear_paquete(proyecto, usuario, datos.horas, datos.inicio, datos.vence, datos.notas)


class PaqueteEditarIn(Entrada):
    id: int
    horas: Decimal | None = None
    inicio: date | None = None
    vence: date | None = None
    notas: str | None = None


@accion("proyectos.paquete_editar", permiso=ADMINISTRAR, efecto=Efecto.ESCRIBE, entrada=PaqueteEditarIn,
        modelo=PaqueteHoras, evento="proyectos.paquete_editado", servicio=servicios.editar_paquete)  # fmt: skip
def paquete_editar(usuario, paquete: PaqueteHoras, datos: PaqueteEditarIn):
    """Corrige un paquete; lo que no viene no cambia. `vence: null` lo deja sin caducidad."""
    campos = {c: getattr(datos, c) for c in servicios.CAMPOS_PAQUETE if c in datos.model_fields_set}
    return servicios.editar_paquete(paquete, usuario, campos)


class MotivoIn(Entrada):
    id: int
    motivo: str = Field(min_length=1, max_length=500)


@accion("proyectos.paquete_cancelar", permiso=ADMINISTRAR, efecto=Efecto.DESTRUCTIVA, entrada=MotivoIn,
        modelo=PaqueteHoras, evento="proyectos.paquete_cancelado", servicio=servicios.cancelar_paquete)  # fmt: skip
def paquete_cancelar(usuario, paquete: PaqueteHoras, datos: MotivoIn):
    """Saca un paquete del saldo, sin borrarlo. Lo que ya consumió se recalcula contra los demás."""
    return servicios.cancelar_paquete(paquete, usuario, datos.motivo)


class RegistrarIn(Entrada):
    proyecto: int
    fecha: date = Field(description="El día trabajado; no puede ser futuro.")
    horas: Decimal = Field(description="Más de 0 y hasta 24, con dos decimales.")
    descripcion: str = ""
    facturable: bool = True
    persona: int | None = Field(None, description="De quién son; sin ella, de quien registra.")


@accion("proyectos.horas_registrar", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=RegistrarIn, modelo=Proyecto,
        pk="proyecto", evento="proyectos.horas_registradas", servicio=servicios.registrar_horas)  # fmt: skip
def horas_registrar(usuario, proyecto: Proyecto, datos: RegistrarIn):
    """Registra horas ya trabajadas en un proyecto abierto. Puede publicar proyectos.paquete_por_agotarse."""
    return servicios.registrar_horas(
        proyecto, usuario, datos.fecha, datos.horas, datos.descripcion, datos.facturable,
        _usuario_de(datos.persona, "persona"),
    )  # fmt: skip


class CorregirIn(Entrada):
    id: int
    motivo: str = Field(min_length=1, max_length=500)
    proyecto: int | None = Field(None, description="Para moverlas a otro proyecto abierto.")
    fecha: date | None = None
    horas: Decimal | None = None
    descripcion: str | None = None
    facturable: bool | None = None


@accion("proyectos.horas_corregir", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=CorregirIn, modelo=RegistroHoras,
        evento="proyectos.horas_corregidas", servicio=servicios.corregir_horas)  # fmt: skip
def horas_corregir(usuario, registro: RegistroHoras, datos: CorregirIn):
    """Corrige un registro que el usuario ve; el antes, el después y el motivo quedan en la bitácora."""
    campos = {c: getattr(datos, c) for c in ("fecha", "horas", "descripcion", "facturable")
              if getattr(datos, c) is not None}  # fmt: skip
    if datos.proyecto is not None:
        campos["proyecto"] = _visible(usuario, Proyecto, datos.proyecto)
    return servicios.corregir_horas(registro, usuario, datos.motivo, campos)


@accion("proyectos.horas_anular", permiso=EDITAR, efecto=Efecto.DESTRUCTIVA, entrada=MotivoIn, modelo=RegistroHoras,
        evento="proyectos.horas_anuladas", servicio=servicios.anular_horas)  # fmt: skip
def horas_anular(usuario, registro: RegistroHoras, datos: MotivoIn):
    """Saca un registro del saldo y de las consultas, sin borrarlo."""
    return servicios.anular_horas(registro, usuario, datos.motivo)


@accion("proyectos.revisar_avisos", permiso=EDITAR, efecto=Efecto.ESCRIBE, servicio=servicios.revisar_avisos)
def revisar_avisos(usuario, datos):
    """Publica proyectos.paquete_por_agotarse de los proyectos visibles que cruzaron el umbral sin que nadie cargara
    horas (un paquete que venció). Para una regla programada."""
    return {"avisados": [p.pk for p in servicios.revisar_avisos(usuario)]}


class ListadoIn(PaginaIn):
    q: str = ""
    estado: str = Field("abiertos", description="«abiertos», «todos» o uno de proyectos.estados.")
    contacto: int | None = None
    responsable: int | None = None


@accion("proyectos.listado", permiso=VER, efecto=Efecto.LEE, entrada=ListadoIn)
def listado(usuario, datos: ListadoIn):
    """Los proyectos que el usuario ve, con su saldo."""
    qs, _ = consultas.filtrar_proyectos(usuario, datos.model_dump(exclude={"pagina", "limite"}))
    filas, pagina = paginar(qs, datos)
    cuentas = consultas.saldos_de(filas)
    return {"proyectos": [resumen_proyecto(p, cuentas[p.pk]) for p in filas], **pagina}


class IdIn(Entrada):
    id: int


@accion("proyectos.detalle", permiso=VER, efecto=Efecto.LEE, entrada=IdIn, modelo=Proyecto)
def detalle(usuario, proyecto: Proyecto, datos: IdIn):
    """Un proyecto con saldo, paquetes, miembros, sus datos extra y su bitácora."""
    paquetes = [
        {"id": p.pk, "horas": p.horas, "inicio": p.inicio, "vence": p.vence, "notas": p.notas, "activo": p.activo}
        for p in proyecto.paquetes.all()
    ]
    return {
        **resumen_proyecto(proyecto, consultas.saldo_de(proyecto)),
        "miembros": [_persona(m) for m in proyecto.miembros.all()], "extra": proyecto.extra, "paquetes": paquetes,
        "ref_actividades": f"{Proyecto._meta.label_lower}:{proyecto.pk}", "bitacora": _bitacora(proyecto),
    }  # fmt: skip


@accion("proyectos.estados", permiso=VER, efecto=Efecto.LEE)
def lista_estados(usuario, datos):
    """Los estados de este proyecto y cuáles no aceptan horas."""
    return {"estados": [{"valor": v, "texto": t} for v, t in estados()], "cerrados": sorted(estados_cerrados())}


@accion("proyectos.personas", permiso=VER, efecto=Efecto.LEE)
def lista_personas(usuario, datos):
    """A quién se le puede asignar un proyecto o cargar horas."""
    return {"personas": [_persona(u) for u in consultas.personas()[:TOPE]]}


class SaldoIn(Entrada):
    id: int
    al: date | None = Field(None, description="El saldo a ese día; sin él, hoy.")


@accion("proyectos.saldo", permiso=VER, efecto=Efecto.LEE, entrada=SaldoIn, modelo=Proyecto)
def saldo(usuario, proyecto: Proyecto, datos: SaldoIn):
    """Horas contratadas, consumidas, disponibles, vencidas y excedidas, en total y por paquete."""
    return resumen_saldo(consultas.saldo_de(proyecto, datos.al))


class PorAgotarseIn(Entrada):
    al: date | None = None


@accion("proyectos.por_agotarse", permiso=VER, efecto=Efecto.LEE, entrada=PorAgotarseIn)
def por_agotarse(usuario, datos: PorAgotarseIn):
    """Los proyectos abiertos que ya pasaron el umbral de consumo o se excedieron."""
    return {"proyectos": [resumen_proyecto(p, s) for p, s in consultas.por_agotarse(usuario, datos.al)[:TOPE]]}


class HorasFiltroIn(PeriodoIn):
    proyecto: int | None = None
    persona: int | None = None
    facturable: Literal["si", "no"] | None = None
    anuladas: bool = False

    def params(self) -> dict:
        return {
            **self.parametros(), "proyecto": self.proyecto, "persona": self.persona, "facturable": self.facturable,
            "anuladas": "1" if self.anuladas else "",
        }  # fmt: skip


class HorasIn(HorasFiltroIn, PaginaIn):
    pass


@accion("proyectos.horas", permiso=VER, efecto=Efecto.LEE, entrada=HorasIn)
def horas(usuario, datos: HorasIn):
    """Las horas que el usuario ve, por mes específico o rango (sin periodo, este mes), con el total del filtro."""
    qs, filtros, periodo = consultas.filtrar_horas(usuario, datos.params())
    filas, pagina = paginar(qs, datos)
    return {
        "horas": [resumen_horas(r) for r in filas], "periodo": periodo_a_json(periodo), "aviso": filtros["aviso"],
        **pagina,
    }  # fmt: skip


@accion("proyectos.horas_detalle", permiso=VER, efecto=Efecto.LEE, entrada=IdIn, modelo=RegistroHoras)
def horas_detalle(usuario, registro: RegistroHoras, datos: IdIn):
    """Un registro con su bitácora: quién lo corrigió, de qué a qué y por qué."""
    return {**resumen_horas(registro), "bitacora": _bitacora(registro)}


class HorasPorIn(HorasFiltroIn):
    agrupar: Literal["proyecto", "persona", "mes"]


@accion("proyectos.horas_por", permiso=VER, efecto=Efecto.LEE, entrada=HorasPorIn)
def horas_por(usuario, datos: HorasPorIn):
    """Suma de horas por proyecto, persona o mes en un periodo (sin periodo, este mes)."""
    qs, filtros, periodo = consultas.filtrar_horas(usuario, datos.params())
    filas = consultas.horas_por(qs, datos.agrupar)
    return {"filas": filas[:TOPE], "total": len(filas), "periodo": periodo_a_json(periodo), "aviso": filtros["aviso"]}


@accion("proyectos.exportar_horas", permiso=VER, efecto=Efecto.LEE, entrada=HorasFiltroIn,
        errores=(DependenciaFaltante,))  # fmt: skip
def exportar_horas(usuario, datos: HorasFiltroIn):
    """El Excel del listado de horas, en base64."""
    qs, _, periodo = consultas.filtrar_horas(usuario, datos.params())
    contenido = generar_excel(consultas.tabla_horas(qs, periodo))
    return {"nombre": f"horas-{timezone.localdate().isoformat()}.xlsx", "contenido": base64.b64encode(contenido).decode()}
