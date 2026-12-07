"""Acciones de servicio: todo lo que hace el módulo, para que un agente lo maneje entero.

Las escrituras devuelven `_salida`, sin asunto, descripción ni comentarios, porque esa salida es la que va en los eventos
y las automatizaciones la leen sin marcar el contexto. Las lecturas que devuelven texto de fuera sí lo marcan.

`servicio.resuelto` y el `servicio.asignado` de un ticket que nace asignado dependen de los datos, y el ejecutor publica
un solo evento fijo por acción. Salen de `_publicar`, con una Ejecucion propia: el motor de automatizaciones lee de ahí
vía y token para no dejar que una regla se dispare a sí misma.
"""

from typing import Literal

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.utils import timezone
from pydantic import Field

from djangom import contexto, permisos
from djangom.acciones import Efecto, Entrada, NoEncontrado, PaginaIn, PeriodoIn, accion, paginar
from djangom.acciones.models import Ejecucion, Evento, Resultado
from djangom.acciones.registro import Repetida
from djangom.contactos.forms import nombre_de_usuario
from djangom.contactos.models import Contacto
from djangom.periodo import periodo_de

from . import consultas, indicadores, servicios
from .apps import MODULO
from .models import Categoria, Comentario, Estado, PoliticaTiempo, Prioridad, Ticket
from .reloj import GrupoEstado

VER = f"{MODULO}.ver"
EDITAR = f"{MODULO}.editar"
ADMINISTRAR = f"{MODULO}.administrar"
PrioridadIn = Literal["baja", "media", "alta", "urgente"]
GrupoIn = Literal["abierto", "proceso", "espera", "resuelto", "cerrado"]
TonoIn = Literal["neutro", "activo", "aviso", "bien", "error"]
FILTROS_LISTADO = ("q", "grupo", "estado", "prioridad", "categoria", "contacto", "asignado")


class SinEntrada(Entrada):
    pass


SIN_ACCION = {
    "estado_inicial": "regla interna de servicio.crear y servicio.reabrir; servicio.estados lo deja ver por su orden",
    "politica_de": "bloque de cálculo de los vencimientos; servicio.politicas las devuelve todas",
    "transicion_permitida": "regla interna de servicio.cambiar_estado: lo que no se permite llega como rechazo",
    "limitado": "regla de alcance traída de apps.py: se ve en lo que devuelven las lecturas y en el rechazo de las escrituras",
    "puede_escribir": "regla interna de las escrituras, que la pantalla consulta: lo que no se permite llega como rechazo",
}


def _persona(usuario) -> dict | None:
    return None if usuario is None else {"id": usuario.pk, "nombre": nombre_de_usuario(usuario)}


def _momento(valor) -> str | None:
    return valor.isoformat() if valor is not None else None


def _estado_json(e: Estado) -> dict:
    return {"id": e.pk, "nombre": e.nombre, "grupo": e.grupo, "tono": e.tono, "activo": e.activo, "orden": e.orden}


def _salida(t: Ticket) -> dict:
    return {
        "id": t.pk,
        "folio": t.folio,
        "estado": {"id": t.estado_id, "nombre": t.estado.nombre, "grupo": t.estado.grupo},
        "prioridad": t.prioridad,
        "asignado": t.asignado_id,
        "vence_respuesta": _momento(t.vence_respuesta),
        "vence_resolucion": _momento(t.vence_resolucion),
    }


def resumen(t: Ticket) -> dict:
    """Un ticket como lo pinta la fila de la lista."""
    r = t.reloj
    return {
        **_salida(t),
        "asunto": t.asunto,
        "contaminado": t.contaminado,
        "contacto": {"id": t.contacto_id, "nombre": t.contacto.nombre},
        "categoria": None if t.categoria_id is None else {"id": t.categoria_id, "nombre": t.categoria.nombre},
        "asignado": _persona(t.asignado),
        "respuesta_vencida": r.respuesta_vencida,
        "resolucion_vencida": r.resolucion_vencida,
        "vencido": r.vencido,
        "reloj_detenido": r.detenido,
        "creado": _momento(t.creado),
    }


def _comentario_json(c: Comentario) -> dict:
    return {
        "id": c.pk,
        "texto": c.texto,
        "publico": c.publico,
        "externo": c.externo,
        "contaminado": c.contaminado,
        "autor": c.autor_externo if c.externo else (nombre_de_usuario(c.autor) if c.autor else ""),
        "creado": _momento(c.creado),
    }


def _marcar(*contaminados) -> None:
    if any(contaminados):
        contexto.contaminar()


def _publicar(nombre_accion: str, evento: str, usuario, t: Ticket, salida: dict) -> None:
    ctx = contexto.actual()
    tipo = ContentType.objects.get_for_model(Ticket)
    ejecucion = Ejecucion.objects.create(
        accion=nombre_accion, usuario=usuario, via=ctx.via, token_id=ctx.token_id, contaminado=ctx.contaminado,
        resultado=Resultado.OK, motivo=f"Publica {evento}.", salida=salida, content_type=tipo, object_id=str(t.pk),
    )  # fmt: skip
    Evento.objects.create(
        nombre=evento, ejecucion=ejecucion, content_type=tipo, object_id=str(t.pk),
        datos={"accion": nombre_accion, "salida": salida},
    )  # fmt: skip


def _usuario_asignable(pk: int | None):
    if pk is None:
        return None
    elegido = servicios.asignables().filter(pk=pk).first()
    if elegido is None:
        raise ValidationError({"asignado": "Esa persona no existe o no puede atender tickets."})
    return elegido


def _categoria(pk: int | None, actual: int | None = None):
    """La categoría elegida; una desactivada solo si es la que el ticket ya tenía."""
    if pk is None:
        return None
    elegida = Categoria.objects.filter(pk=pk).first()
    if elegida is None or not (elegida.activa or pk == actual):
        raise ValidationError({"categoria": "Esa categoría no existe o ya no está activa."})
    return elegida


def _estado(pk: int) -> Estado:
    elegido = Estado.objects.filter(pk=pk).first()
    if elegido is None:
        raise ValidationError({"estado": "Ese estado no existe."})
    return elegido


class CrearIn(Entrada):
    contacto: int
    asunto: str = Field(min_length=1, max_length=200)
    descripcion: str = ""
    prioridad: PrioridadIn = "media"
    categoria: int | None = None
    asignado: int | None = None
    externo: bool = Field(False, description="El texto viene de fuera del CRM: queda marcado como contaminado.")
    extra: dict = Field(default_factory=dict)


@accion("servicio.crear", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=CrearIn, evento="servicio.creado",
        servicio=servicios.crear)  # fmt: skip
def crear(usuario, datos: CrearIn):
    """Abre un ticket con su folio y sus vencimientos. Si nace asignado, publica además servicio.asignado."""
    contacto_visible = permisos.obtener(usuario, Contacto.objects.filter(activo=True), pk=datos.contacto)
    asignado = _usuario_asignable(datos.asignado)
    t = servicios.crear(
        usuario,
        {
            "contacto": contacto_visible, "asunto": datos.asunto, "descripcion": datos.descripcion,
            "prioridad": datos.prioridad, "categoria": _categoria(datos.categoria), "asignado": asignado,
            "extra": datos.extra,
        },
        externo=datos.externo,
    )  # fmt: skip
    if asignado is not None:
        _publicar("servicio.crear", "servicio.asignado", usuario, t, _salida(t))
    return t


class EditarIn(Entrada):
    """Solo cambian los campos que vienen; `categoria: null` la quita."""

    id: int
    asunto: str = Field("", max_length=200)
    descripcion: str = ""
    categoria: int | None = None
    extra: dict = Field(default_factory=dict)


@accion("servicio.editar", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=EditarIn, modelo=Ticket,
        evento="servicio.editado", servicio=servicios.editar)  # fmt: skip
def editar(usuario, t: Ticket, datos: EditarIn):
    """Cambia asunto, descripción, categoría o `extra`. El estado, la prioridad y el asignado tienen su propia acción."""
    campos = {nombre: getattr(datos, nombre) for nombre in datos.model_fields_set - {"id"}}
    if "categoria" in campos:
        campos["categoria"] = _categoria(campos["categoria"], t.categoria_id)
    return _salida(servicios.editar(t, usuario, campos))


class AsignarIn(Entrada):
    id: int
    asignado: int | None = Field(description="Id de servicio.asignables; null quita la asignación.")


@accion("servicio.asignar", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=AsignarIn, modelo=Ticket,
        evento="servicio.asignado", servicio=servicios.asignar)  # fmt: skip
def asignar(usuario, t: Ticket, datos: AsignarIn):
    """Asigna el ticket. Quien tiene alcance limitado deja de verlo si se lo pasa a otra persona."""
    if t.asignado_id == datos.asignado:
        return Repetida(_salida(t), "Ya estaba asignado así.")
    return _salida(servicios.asignar(t, _usuario_asignable(datos.asignado), usuario))


class TomarIn(Entrada):
    id: int


@accion("servicio.tomar", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=TomarIn, servicio=servicios.tomar)
def tomar(usuario, datos: TomarIn):
    """Toma un ticket de la cola: queda asignado a quien llama. De dos a la vez gana uno y el otro recibe el error.

    Sin `modelo`: quien perdió ya no ve el ticket y el «no se encontró» del ejecutor no le diría qué pasó. El mismo texto
    sale para un id que no existe, así que tampoco confirma que un ticket ajeno exista. Publica `servicio.asignado`."""
    t = permisos.visibles(usuario, Ticket).filter(pk=datos.id).first()
    if t is None:
        raise NoEncontrado(f"El ticket {datos.id} no está en la cola: otra persona ya lo tomó, o no existe.")
    if t.asignado_id == usuario.pk:
        return Repetida(_salida(t), "Ya era suyo.")
    t = servicios.tomar(t, usuario)
    _publicar("servicio.tomar", "servicio.asignado", usuario, t, _salida(t))
    return _salida(t)


class CambiarEstadoIn(Entrada):
    id: int
    estado: int = Field(description="Id de servicio.estados.")
    nota: str = Field("", max_length=1000)


@accion("servicio.cambiar_estado", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=CambiarEstadoIn, modelo=Ticket,
        evento="servicio.estado_cambiado", servicio=servicios.cambiar_estado)  # fmt: skip
def cambiar_estado(usuario, t: Ticket, datos: CambiarEstadoIn):
    """Pasa el ticket a otro estado. Un estado de espera detiene el reloj y salir de él recorre los vencimientos; llegar
    a uno resuelto publica además servicio.resuelto. Uno resuelto o cerrado se reabre con servicio.reabrir."""
    if t.estado_id == datos.estado:
        return Repetida(_salida(t), "Ya estaba en ese estado.")
    grupo_antes = t.estado.grupo
    actual = servicios.cambiar_estado(t, _estado(datos.estado), usuario, nota=datos.nota)
    salida = _salida(actual)
    if actual.estado.grupo == GrupoEstado.RESUELTO and grupo_antes != GrupoEstado.RESUELTO:
        _publicar("servicio.cambiar_estado", "servicio.resuelto", usuario, actual, salida)
    return salida


class CambiarPrioridadIn(Entrada):
    id: int
    prioridad: PrioridadIn


@accion("servicio.cambiar_prioridad", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=CambiarPrioridadIn, modelo=Ticket,
        evento="servicio.prioridad_cambiada", servicio=servicios.cambiar_prioridad)  # fmt: skip
def cambiar_prioridad(usuario, t: Ticket, datos: CambiarPrioridadIn):
    """Cambia la prioridad y recalcula los vencimientos con la política de la nueva."""
    if t.prioridad == datos.prioridad:
        return Repetida(_salida(t), "Ya tenía esa prioridad.")
    return _salida(servicios.cambiar_prioridad(t, datos.prioridad, usuario))


class ReabrirIn(Entrada):
    id: int
    estado: int | None = Field(None, description="Id de un estado no final; sin él, el estado inicial.")
    motivo: str = Field("", max_length=1000)


@accion("servicio.reabrir", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=ReabrirIn, modelo=Ticket,
        evento="servicio.reabierto", servicio=servicios.reabrir)  # fmt: skip
def reabrir(usuario, t: Ticket, datos: ReabrirIn):
    """Vuelve a trabajar un ticket resuelto o cerrado. El tiempo que estuvo final no cuenta en su reloj."""
    destino = _estado(datos.estado) if datos.estado is not None else None
    return _salida(servicios.reabrir(t, usuario, estado=destino, motivo=datos.motivo))


class ComentarIn(Entrada):
    id: int
    texto: str = Field(min_length=1, max_length=10000)
    publico: bool = False
    externo: bool = Field(False, description="Lo escribió el cliente: es público y no cuenta como respuesta.")
    autor_externo: str = Field("", max_length=120)


@accion("servicio.comentar", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=ComentarIn, modelo=Ticket,
        evento="servicio.comentado", servicio=servicios.comentar)  # fmt: skip
def comentar(usuario, t: Ticket, datos: ComentarIn):
    """Agrega un comentario interno o público. El primero público nuestro cuenta como primera respuesta."""
    c = servicios.comentar(
        t, usuario, datos.texto, publico=datos.publico, externo=datos.externo, autor_externo=datos.autor_externo
    )
    return {"id": t.pk, "folio": t.folio, "comentario": c.pk, "publico": c.publico, "externo": c.externo}


@accion("servicio.publicar_vencidos", permiso=ADMINISTRAR, efecto=Efecto.ESCRIBE, entrada=SinEntrada,
        servicio=servicios.publicar_vencidos)  # fmt: skip
def publicar_vencidos(usuario, datos: SinEntrada):
    """Publica servicio.vencido de lo que venció, una sola vez por ticket, tipo y vencimiento. Se puede repetir."""
    return servicios.publicar_vencidos()


class GuardarEstadoIn(Entrada):
    """Sin `id` da de alta; con `id` solo cambian los campos que vienen."""

    id: int | None = None
    nombre: str = Field("", max_length=60)
    orden: int = Field(0, ge=0)
    grupo: GrupoIn = "abierto"
    tono: TonoIn = "neutro"
    activo: bool = True


@accion("servicio.guardar_estado", permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, entrada=GuardarEstadoIn,
        evento="servicio.estado_guardado", servicio=servicios.guardar_estado)  # fmt: skip
def guardar_estado(usuario, datos: GuardarEstadoIn):
    """Da de alta o cambia un estado. Se desactiva con `activo`; con tickets, su grupo ya no cambia."""
    estado = _estado(datos.id) if datos.id is not None else None
    campos = {n: getattr(datos, n) for n in datos.model_fields_set - {"id"}}
    if estado is None:
        campos = {"orden": datos.orden, "grupo": datos.grupo, "tono": datos.tono, "activo": datos.activo, **campos}
    return servicios.guardar_estado(usuario, campos, estado)


class GuardarCategoriaIn(Entrada):
    """Sin `id` da de alta; con `id` solo cambian los campos que vienen."""

    id: int | None = None
    nombre: str = Field("", max_length=80)
    orden: int = Field(0, ge=0)
    activa: bool = True


@accion("servicio.guardar_categoria", permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, entrada=GuardarCategoriaIn,
        evento="servicio.categoria_guardada", servicio=servicios.guardar_categoria)  # fmt: skip
def guardar_categoria(usuario, datos: GuardarCategoriaIn):
    """Da de alta o cambia una categoría. Se desactiva con `activa`."""
    categoria = None
    if datos.id is not None:
        categoria = Categoria.objects.filter(pk=datos.id).first()
        if categoria is None:
            raise ValidationError({"id": "Esa categoría no existe."})
    campos = {n: getattr(datos, n) for n in datos.model_fields_set - {"id"}}
    if categoria is None:
        campos = {"orden": datos.orden, "activa": datos.activa, **campos}
    return servicios.guardar_categoria(usuario, campos, categoria)


class FijarPoliticaIn(Entrada):
    prioridad: PrioridadIn
    horas_respuesta: int = Field(ge=1)
    horas_resolucion: int = Field(ge=1)


@accion("servicio.fijar_politica", permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, entrada=FijarPoliticaIn,
        evento="servicio.politica_fijada", servicio=servicios.fijar_politica)  # fmt: skip
def fijar_politica(usuario, datos: FijarPoliticaIn):
    """Fija las horas de reloj corrido de una prioridad. Rige para tickets nuevos y los que cambien de prioridad."""
    return servicios.fijar_politica(usuario, datos.prioridad, datos.horas_respuesta, datos.horas_resolucion)


class ListadoIn(PeriodoIn, PaginaIn):
    """Los filtros de la lista; el periodo es el de alta. Sin `grupo`, los vivos (todos si se da `estado`)."""

    q: str = Field("", max_length=120, description="Texto en folio, asunto, descripción o contacto.")
    grupo: Literal["vivos", "finales", "todos"] | None = None
    estado: int | None = None
    prioridad: PrioridadIn | None = None
    categoria: int | None = None
    contacto: int | None = None
    asignado: str = Field("", description="«yo», «sin» o el id de una persona; vacío, todos.")
    vencidos: bool = False


@accion("servicio.listado", permiso=VER, efecto=Efecto.LEE, entrada=ListadoIn)
def listado(usuario, datos: ListadoIn):
    """Los tickets que ve el usuario, con los filtros de la lista. El asunto de fuera marca el contexto."""
    params = {n: str(getattr(datos, n)) for n in FILTROS_LISTADO if getattr(datos, n) is not None}
    params["vencidos"] = "1" if datos.vencidos else ""
    qs, filtros, _ = consultas.filtrar(usuario, {**params, **datos.parametros()})
    filas, pagina = paginar(qs, datos)
    _marcar(*(t.contaminado for t in filas))
    return {"tickets": [resumen(t) for t in filas], "aviso": filtros["aviso"], **pagina}


class ColaIn(PaginaIn):
    pass


@accion("servicio.cola", permiso=VER, efecto=Efecto.LEE, entrada=ColaIn)
def cola(usuario, datos: ColaIn):
    """Lo vivo sin asignar que el usuario ve, para tomar con servicio.tomar. El asunto de fuera marca el contexto."""
    filas, pagina = paginar(consultas.cola(usuario), datos)
    _marcar(*(t.contaminado for t in filas))
    return {"tickets": [resumen(t) for t in filas], **pagina}


class DetalleIn(Entrada):
    id: int


@accion("servicio.detalle", permiso=VER, efecto=Efecto.LEE, entrada=DetalleIn, modelo=Ticket)
def detalle(usuario, t: Ticket, datos: DetalleIn):
    """Un ticket con su descripción y los comentarios que este usuario puede leer: los internos piden servicio.editar."""
    comentarios = list(consultas.comentarios_para(usuario, t))
    _marcar(t.contaminado, *(c.contaminado for c in comentarios))
    return {
        **resumen(t),
        "descripcion": t.descripcion,
        "extra": t.extra,
        "primera_respuesta": _momento(t.primera_respuesta),
        "resuelto_en": _momento(t.resuelto_en),
        "cerrado_en": _momento(t.cerrado_en),
        "segundos_respuesta": t.segundos_respuesta,
        "segundos_resolucion": t.segundos_resolucion,
        "pausa_segundos": t.pausa_segundos,
        "comentarios": [_comentario_json(c) for c in comentarios],
    }


class ConversacionIn(Entrada):
    id: int


@accion("servicio.conversacion", permiso=VER, efecto=Efecto.LEE, entrada=ConversacionIn, modelo=Ticket)
def conversacion(usuario, t: Ticket, datos: ConversacionIn):
    """La lectura de la vía externa: asunto, descripción y comentarios públicos, nunca los internos, sea quien sea el que
    lee. Marca el contexto: lo público se trata como texto de terceros."""
    publica = consultas.conversacion_publica(t)
    contexto.contaminar()
    return {**publica, "comentarios": [_comentario_json(c) for c in publica["comentarios"]]}


@accion("servicio.estados", permiso=VER, efecto=Efecto.LEE, entrada=SinEntrada)
def estados(usuario, datos: SinEntrada):
    """Los estados activos en su orden, con su grupo."""
    return {"estados": [_estado_json(e) for e in Estado.objects.filter(activo=True).order_by("orden", "pk")]}


@accion("servicio.categorias", permiso=VER, efecto=Efecto.LEE, entrada=SinEntrada)
def categorias(usuario, datos: SinEntrada):
    """Las categorías activas."""
    filas = Categoria.objects.filter(activa=True)
    return {"categorias": [{"id": c.pk, "nombre": c.nombre, "orden": c.orden} for c in filas]}


@accion("servicio.politicas", permiso=VER, efecto=Efecto.LEE, entrada=SinEntrada)
def politicas(usuario, datos: SinEntrada):
    """Las horas de responder y resolver por prioridad. Una prioridad que no sale no tiene vencimientos."""
    filas = {p.prioridad: p for p in PoliticaTiempo.objects.all()}
    return {
        "politicas": [
            {"prioridad": v, "horas_respuesta": filas[v].horas_respuesta, "horas_resolucion": filas[v].horas_resolucion}
            for v in Prioridad.values
            if v in filas
        ]
    }


class AsignablesIn(PaginaIn):
    pass


@accion("servicio.asignables", permiso=EDITAR, efecto=Efecto.LEE, entrada=AsignablesIn, servicio=servicios.asignables)
def asignables(usuario, datos: AsignablesIn):
    """Las personas a las que se les puede asignar un ticket."""
    filas, pagina = paginar(servicios.asignables(), datos)
    return {"personas": [_persona(u) for u in filas], **pagina}


class IndicadoresIn(PeriodoIn):
    """Sin periodo, el mes en curso."""


@accion("servicio.indicadores", permiso=VER, efecto=Efecto.LEE, entrada=IndicadoresIn)
def ver_indicadores(usuario, datos: IndicadoresIn):
    """Sobre lo que el usuario ve. `abiertos` y `vencidos` son la cola viva de hoy: no dependen del periodo ni de la fecha
    de creación. `creados`, `resueltos` y los tiempos medios (en horas, sin pausas) son el flujo del mes o rango."""
    periodo = periodo_de(datos.parametros(), timezone.localdate(), defecto="este_mes")
    return {
        "periodo": {"desde": periodo.desde.isoformat(), "hasta": periodo.hasta.isoformat()},
        **_cifras(indicadores.resumen(permisos.visibles(usuario, Ticket), periodo)),
    }


def _cifras(r: indicadores.Indicadores) -> dict:
    return {
        "creados": r.creados,
        "abiertos": r.abiertos,
        "vencidos": r.vencidos,
        "resueltos": r.resueltos,
        "horas_primera_respuesta": r.horas_primera_respuesta,
        "horas_resolucion": r.horas_resolucion,
    }
