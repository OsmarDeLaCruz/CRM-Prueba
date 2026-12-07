"""Acciones de actividades: lo que una persona hace en «Mi agenda», el detalle y la ficha de un registro, para que un
agente lo haga igual (docs/plataforma.md, «Contratos → acciones»).

Escritura: crear, editar, reprogramar, completar y cancelar, cada una con el servicio que cubre. Las vistas las llaman
por `acciones.ejecutar` y siguen usando sus formularios para pintar y validar. Aquí se repiten las reglas de los
formularios que un agente se saltaría (no agendar al pasado, responsable que puede tener actividades), con las
funciones de formularios.py para que digan lo mismo.

Lectura: agenda (los filtros de la vista: responsable, tipo y periodo), detalle, del_objeto (lo que pinta la ficha),
tipos y responsables. Devuelven dicts JSON con lo que muestra la UI y un tope explícito por lista.

Los objetos relacionados viajan como «app.modelo:pk» (servicios.ref_de), igual que en ?objeto= del alta.
"""

from datetime import date, time
from typing import Literal

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.db.models import Model
from django.http import Http404
from django.utils import timezone
from pydantic import Field

from djangom import permisos
from djangom.acciones import Efecto, Entrada, PaginaIn, PeriodoIn, accion, paginar
from djangom.conf import ajuste
from djangom.periodo import periodo_y_aviso

from . import servicios
from .apps import MODULO
from .formularios import revisar_fecha
from .models import Actividad, Estado, orden, tipo_por_defecto, tipos

VER = f"{MODULO}.ver"
EDITAR = f"{MODULO}.editar"
# Tope de cualquier lista que devuelve una lectura: un agente pide un periodo o un registro para ver lo demás.
TOPE = 200

SIN_ACCION = {
    "modelo_permitido": "regla interna de crear: un modelo no permitido responde «no encontrado» en actividades.crear",
    "ref_de": "formato de la referencia: las lecturas ya devuelven `objeto.ref` de cada actividad",
    "objeto_de_ref": "lo resuelven actividades.crear y actividades.del_objeto, que además revisan que se vea",
    "responsables_de": "el select del formulario; la acción revisa con ve_el_objeto",
    "ve_el_objeto": "regla interna de crear, editar y completar: el responsable debe ver el módulo y la fila del objeto",
    "visibles": "bloque de consulta: toda lectura ya filtra por lo que el usuario ve",
    "pendientes": "bloque de consulta de actividades.agenda (grupos vencidas, hoy y próximas)",
    "vencidas": "grupo «vencidas» de actividades.agenda",
    "de_hoy": "grupo «hoy» de actividades.agenda",
    "proximas": "grupo «proximas» de actividades.agenda",
    "cerradas_el": "grupo «cerradas» de actividades.agenda sin periodo",
    "de_responsable": "filtro `responsable` de actividades.agenda",
    "en_periodo": "filtros de periodo de actividades.agenda (mes, trimestre, año, rango o atajo)",
    "conteo_vencidas": "el número del menú: `total` del grupo «vencidas» de actividades.agenda con responsable «yo»",
    "nombre_de": "texto de presentación: va como `nombre` en cada persona que devuelven las lecturas",
    "cuando": "texto de presentación: va como `cuando` en cada actividad que devuelven las lecturas",
    "orden": "orden de las consultas: las listas ya salen ordenadas",
    "tipo_por_defecto": "lo devuelve actividades.tipos como `defecto`",
}


def _persona(usuario) -> dict | None:
    return None if usuario is None else {"id": usuario.pk, "nombre": servicios.nombre_de(usuario)}


def _objeto_de(actividad: Actividad) -> dict | None:
    if not actividad.content_type_id:
        return None
    tipo = ContentType.objects.get_for_id(actividad.content_type_id)
    return {"ref": f"{tipo.app_label}.{tipo.model}:{actividad.object_id}", "texto": actividad.objeto_texto}


def _momento(valor) -> str | None:
    return valor.isoformat() if valor is not None else None


def resumen(actividad: Actividad, hoy: date) -> dict:
    """Una actividad como la pinta la fila de la agenda (_fila.html)."""
    return {
        "id": actividad.pk,
        "titulo": actividad.titulo,
        "tipo": actividad.tipo,
        "tipo_texto": actividad.get_tipo_display(),
        "vence": actividad.vence.isoformat(),
        "hora": actividad.hora.isoformat(timespec="minutes") if actividad.hora else None,
        "cuando": servicios.cuando(actividad, hoy),
        "estado": actividad.estado,
        "estado_texto": actividad.get_estado_display(),
        "vencida": actividad.vencida_al(hoy),
        "responsable": _persona(actividad.responsable),
        "objeto": _objeto_de(actividad),
    }


def _responsable(usuario, pk: int | None, objeto=None):
    """El usuario al que se asigna: el mismo que ejecuta, o uno de servicios.responsables(), como en el formulario.
    Con `objeto`, además debe ver su módulo y su fila (T1-13, cimejal ccbb83b): nadie queda a cargo de lo que no ve,
    tampoco quien se asigna a sí mismo: ver la fila no basta si el modelo no tiene alcance (auditoría 2026-11-08)."""
    if pk is None or pk == usuario.pk:
        elegido = usuario
    else:
        elegido = servicios.responsables().filter(pk=pk).first()
        if elegido is None:
            raise ValidationError({"responsable": "Ese responsable no existe o no puede tener actividades."})
    if not servicios.ve_el_objeto(elegido, objeto):
        raise ValidationError({"responsable": "Ese responsable no ve el registro de la actividad."})
    return elegido


def _fecha(campo: str, fecha: date, hoy: date, pasada_permitida: date | None = None) -> None:
    if error := revisar_fecha(fecha, hoy, pasada_permitida=pasada_permitida):
        raise ValidationError({campo: error})


def _objeto_visible(usuario, ref: str) -> Model:
    objeto = servicios.objeto_de_ref(ref)
    if objeto is None:
        raise Http404("Registro no encontrado")
    return permisos.exigir(usuario, objeto)


class CrearIn(Entrada):
    titulo: str = Field(min_length=1, max_length=200)
    vence: date
    hora: time | None = None
    tipo: str | None = Field(None, description="Uno de actividades.tipos; sin él, el tipo por defecto.")
    notas: str = ""
    responsable: int | None = Field(None, description="Id de actividades.responsables; sin él, quien la agenda.")
    objeto: str = Field("", max_length=200, description="Registro relacionado, «app.modelo:pk».")


@accion("actividades.crear", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=CrearIn, evento="actividades.creada",
        errores=(servicios.DatoInvalido,), servicio=servicios.crear)  # fmt: skip
def crear(usuario, datos: CrearIn):
    """Agenda una actividad, suelta o colgada de un registro. No se agenda al pasado."""
    _fecha("vence", datos.vence, timezone.localdate())
    objeto = _objeto_visible(usuario, datos.objeto) if datos.objeto else None
    return servicios.crear(
        usuario,
        titulo=datos.titulo,
        vence=datos.vence,
        tipo=datos.tipo,
        hora=datos.hora,
        notas=datos.notas,
        responsable=_responsable(usuario, datos.responsable, objeto),
        objeto=objeto,
    )


class EditarIn(Entrada):
    """Solo cambian los campos que vienen; `hora: null` quita la hora y `responsable: null` la pasa a quien edita."""

    id: int
    titulo: str = Field("", max_length=200)
    vence: date | None = None
    hora: time | None = None
    tipo: str = ""
    notas: str = ""
    responsable: int | None = None


@accion("actividades.editar", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=EditarIn, modelo=Actividad,
        evento="actividades.editada", errores=(servicios.ActividadCerrada, servicios.DatoInvalido),
        servicio=servicios.editar)  # fmt: skip
def editar(usuario, actividad: Actividad, datos: EditarIn):
    """Cambia los datos de una actividad pendiente. Una vencida conserva su fecha; moverla es a hoy o después."""
    campos = {nombre: getattr(datos, nombre) for nombre in datos.model_fields_set - {"id"}}
    if campos.get("vence") is not None:
        _fecha("vence", campos["vence"], timezone.localdate(), pasada_permitida=actividad.vence)
    if "responsable" in campos:
        campos["responsable"] = _responsable(usuario, campos["responsable"], actividad.objeto)
    return servicios.editar(actividad, usuario, **campos)


class ReprogramarIn(Entrada):
    """Sin `hora` se conserva la que tenía; `hora: null` la quita."""

    id: int
    vence: date
    hora: time | None = None
    motivo: str = Field("", max_length=200)


@accion("actividades.reprogramar", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=ReprogramarIn, modelo=Actividad,
        evento="actividades.reprogramada", errores=(servicios.ActividadCerrada, servicios.DatoInvalido),
        servicio=servicios.reprogramar)  # fmt: skip
def reprogramar(usuario, actividad: Actividad, datos: ReprogramarIn):
    """Mueve una actividad pendiente a otra fecha, de hoy en adelante. El motivo queda en el historial."""
    _fecha("vence", datos.vence, timezone.localdate())
    hora = datos.hora if "hora" in datos.model_fields_set else servicios._SIN_CAMBIO
    return servicios.reprogramar(actividad, usuario, datos.vence, hora=hora, motivo=datos.motivo)


class SiguienteIn(Entrada):
    """El siguiente paso: hereda el registro relacionado y, sin tipo ni responsable, los de la que se completa."""

    titulo: str = Field(min_length=1, max_length=200)
    vence: date
    hora: time | None = None
    tipo: str | None = None
    responsable: int | None = None
    notas: str = ""


class CompletarIn(Entrada):
    id: int
    resultado: str = ""
    siguiente: SiguienteIn | None = None


@accion("actividades.completar", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=CompletarIn, modelo=Actividad,
        evento="actividades.completada", errores=(servicios.ActividadCerrada, servicios.DatoInvalido),
        servicio=servicios.completar)  # fmt: skip
def completar(usuario, actividad: Actividad, datos: CompletarIn):
    """Marca una actividad pendiente como hecha y, si se pide, agenda el siguiente paso en la misma operación.
    Devuelve {"actividad", "siguiente"}."""
    siguiente = None
    if datos.siguiente is not None:
        _fecha("siguiente.vence", datos.siguiente.vence, timezone.localdate())
        siguiente = datos.siguiente.model_dump()
        if datos.siguiente.responsable is not None:
            siguiente["responsable"] = _responsable(usuario, datos.siguiente.responsable, actividad.objeto)
        elif not servicios.ve_el_objeto(actividad.responsable or usuario, actividad.objeto):
            # Sin responsable, el servicio hereda el de la que se cierra (o quien completa): también debe ver el objeto.
            raise ValidationError({"siguiente.responsable": "Ese responsable no ve el registro de la actividad."})
    nueva = servicios.completar(actividad, usuario, datos.resultado, siguiente=siguiente)
    return {"actividad": actividad, "siguiente": nueva}


class CancelarIn(Entrada):
    id: int
    motivo: str = Field("", max_length=500)


@accion("actividades.cancelar", permiso=EDITAR, efecto=Efecto.DESTRUCTIVA, entrada=CancelarIn, modelo=Actividad,
        evento="actividades.cancelada", errores=(servicios.ActividadCerrada,), servicio=servicios.cancelar)  # fmt: skip
def cancelar(usuario, actividad: Actividad, datos: CancelarIn):
    """Cancela una actividad pendiente; no se borra, el motivo queda como su resultado."""
    return servicios.cancelar(actividad, usuario, datos.motivo)


class AgendaIn(PeriodoIn):
    """Los filtros de «Mi agenda». Periodo: a lo más uno de `atajo`, `mes`, `anio` (con `trimestre` opcional) o el
    rango `desde`/`hasta` (un extremo basta). Sin periodo: todas las vencidas, hoy, las próximas hasta `limite` y lo
    cerrado hoy."""

    responsable: Literal["yo", "todas"] | int = Field(
        "yo", description="«yo», «todas» (lo que el usuario ve) o el id de una persona (solo quien administra)."
    )
    tipo: str = Field("", description="Uno de actividades.tipos; vacío, todos.")
    limite: int | None = Field(None, ge=1, le=TOPE, description="Por grupo; sin él, ACTIVIDADES_PROXIMAS_MAX.")


@accion("actividades.agenda", permiso=VER, efecto=Efecto.LEE, entrada=AgendaIn, servicio=servicios.agenda)
def agenda(usuario, datos: AgendaIn):
    """«Mi agenda»: vencidas, hoy, próximas y cerradas, con los filtros de la pantalla. Cada grupo trae `total` y
    `ocultas` (las que pasan de `limite`). Sin `pagina`: son grupos de una sola vista y cada uno se acota por su
    cuenta; para recorrer todas las de un registro, `actividades.del_objeto` pagina."""
    hoy = timezone.localdate()
    administra = permisos.nivel_de(usuario, MODULO) == "administrar"
    qs = servicios.visibles(usuario)
    # Lo mismo que vistas.agenda: el propio id es «yo» y un id ajeno de quien no administra es «todas».
    responsable = "yo" if datos.responsable == usuario.pk else datos.responsable
    if responsable == "yo":
        qs = qs.filter(responsable=usuario)
    elif administra and isinstance(responsable, int):
        qs = qs.filter(responsable_id=responsable)
    else:
        responsable = "todas"
    if datos.tipo:
        if datos.tipo not in dict(tipos()):
            raise ValidationError({"tipo": f"Tipo de actividad desconocido: {datos.tipo!r}."})
        qs = qs.filter(tipo=datos.tipo)
    periodo, aviso = periodo_y_aviso(datos.parametros(), hoy, defecto=None)
    limite = datos.limite or ajuste("ACTIVIDADES_PROXIMAS_MAX", 50)
    resultado = servicios.agenda(qs, hoy, periodo, limite=limite)
    return {
        "hoy": hoy.isoformat(),
        "filtros": {"responsable": responsable, "tipo": datos.tipo},
        "periodo": None
        if periodo is None
        else {"desde": periodo.desde.isoformat(), "hasta": periodo.hasta.isoformat(), "etiqueta": periodo.etiqueta},
        "aviso": aviso,
        "grupos": [
            {
                "clave": g.clave,
                "titulo": g.titulo,
                "total": g.total,
                "ocultas": max(g.total - min(len(g.actividades), limite), 0),
                "actividades": [resumen(a, hoy) for a in g.actividades[:limite]],
            }
            for g in resultado.grupos
        ],
    }


class DetalleIn(Entrada):
    id: int


@accion("actividades.detalle", permiso=VER, efecto=Efecto.LEE, entrada=DetalleIn, modelo=Actividad)
def detalle(usuario, actividad: Actividad, datos: DetalleIn):
    """Una actividad con sus notas, su cierre y su seguimiento (la anterior y las siguientes que el usuario ve). El
    historial de cambios es de djangom.auditoria."""
    hoy = timezone.localdate()
    anterior = None
    if actividad.anterior_id:
        anterior = servicios.visibles(usuario).filter(pk=actividad.anterior_id).first()
    siguientes = servicios.visibles(usuario, actividad.siguientes.all()).select_related("responsable")
    return {
        **resumen(actividad, hoy),
        "notas": actividad.notas,
        "resultado": actividad.resultado,
        "creada_en": _momento(actividad.creada_en),
        "creada_por": _persona(actividad.creada_por),
        "cerrada_en": _momento(actividad.cerrada_en),
        "cerrada_por": _persona(actividad.cerrada_por),
        "anterior": resumen(anterior, hoy) if anterior else None,
        "siguientes": [resumen(a, hoy) for a in siguientes.order_by(*orden())[:TOPE]],
    }


class DelObjetoIn(PaginaIn):
    objeto: str = Field(min_length=1, max_length=200, description="Registro, «app.modelo:pk».")
    cerradas: int = Field(5, ge=0, le=50, description="Cuántas de las últimas cerradas.")
    limite: int = Field(100, ge=1, le=TOPE, description="Pendientes por página.")


@accion("actividades.del_objeto", permiso=VER, efecto=Efecto.LEE, entrada=DelObjetoIn, servicio=servicios.del_objeto,
        version=2)  # fmt: skip
def del_objeto(usuario, datos: DelObjetoIn):
    """Las actividades de un registro, como en su ficha: las pendientes y las últimas cerradas."""
    hoy = timezone.localdate()
    objeto = _objeto_visible(usuario, datos.objeto)
    qs = servicios.del_objeto(objeto, servicios.visibles(usuario)).select_related("responsable")
    pendientes, pagina = paginar(qs.filter(estado=Estado.PENDIENTE).order_by(*orden()), datos)
    cerradas = qs.exclude(estado=Estado.PENDIENTE).order_by("-cerrada_en", "-pk")[: datos.cerradas]
    return {
        "objeto": {"ref": servicios.ref_de(objeto), "texto": str(objeto)},
        "pendientes": [resumen(a, hoy) for a in pendientes],
        **pagina,
        "cerradas": [resumen(a, hoy) for a in cerradas],
    }


@accion("actividades.tipos", permiso=VER, efecto=Efecto.LEE, servicio=tipos)
def tipos_(usuario, datos):
    """Los tipos de actividad de este CRM y el que se usa si no se dice."""
    return {"tipos": [{"valor": v, "etiqueta": e} for v, e in tipos()], "defecto": tipo_por_defecto()}


class ResponsablesIn(PaginaIn):
    limite: int = Field(TOPE, ge=1, le=TOPE)


@accion("actividades.responsables", permiso=EDITAR, efecto=Efecto.LEE, entrada=ResponsablesIn,
        servicio=servicios.responsables, version=2)  # fmt: skip
def responsables(usuario, datos: ResponsablesIn):
    """A quién se le puede asignar una actividad (el selector «Responsable» del alta)."""
    filas, pagina = paginar(servicios.responsables(), datos)
    return {"responsables": [_persona(u) for u in filas], **pagina}
