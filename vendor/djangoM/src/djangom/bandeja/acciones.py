"""Acciones de la bandeja: todo lo que hace una persona lo hace un agente, con el mismo permiso y el mismo alcance por
bandeja (lo ajeno responde «no encontrado»).

Lo escrito por un tercero (mensajes, nombres visibles, el crudo) marca el contexto con `contexto.contaminar()` y viaja
con `contaminado: true`. Las escrituras devuelven solo lo propio: no contaminan.

`bandeja.responder` e `.iniciar` son `externa`: salen a un tercero al confirmar. La bitácora guarda la huella de los
archivos, no su contenido.
"""

from datetime import date
from typing import Literal

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.urls import NoReverseMatch, reverse
from django.utils import timezone
from pydantic import Field

from djangom import contexto, permisos
from djangom.acciones import Efecto, Entrada, PaginaIn, PeriodoIn, accion, paginar
from djangom.adjuntos.acciones import ArchivoIn, _archivo
from djangom.contactos.models import Contacto
from djangom.periodo import periodo_y_aviso

from . import canales, consultas, mantenimiento, push, servicios, tiempo_real
from .apps import MODULO
from .models import (
    AdjuntoDeMensaje,
    Bandeja,
    Conversacion,
    EstadoAdjunto,
    EstadoConversacion,
    EventoEntrante,
    IdentidadDeCanal,
    Mensaje,
)

VER = f"{MODULO}.ver"
EDITAR = f"{MODULO}.editar"
ADMINISTRAR = f"{MODULO}.administrar"
TOPE_MENSAJES = 200

SIN_ACCION = {
    "revisar_envio": "regla interna de bandeja.responder; lo que se puede mandar se lee en bandeja.opciones_de_envio",
}

Estado = Literal[tuple(EstadoConversacion.values)]  # type: ignore[valid-type]


def _momento(valor) -> str | None:
    return valor.isoformat() if valor is not None else None


def _persona(usuario) -> dict | None:
    return None if usuario is None else {"id": usuario.pk, "nombre": usuario.get_username()}


def _webhook(bandeja: Bandeja) -> str | None:
    """La ruta de su webhook; None si el CRM no montó `djangom.bandeja.urls`."""
    try:
        return reverse("djangom_bandeja:webhook", args=[bandeja.clave])
    except NoReverseMatch:
        return None


def resumen_bandeja(bandeja: Bandeja) -> dict:
    return {
        "id": bandeja.pk, "nombre": bandeja.nombre, "canal": bandeja.canal, "activa": bandeja.activa,
        "bot_id": bandeja.bot_id,
    }  # fmt: skip


def resumen_identidad(identidad: IdentidadDeCanal, usuario) -> dict:
    """Sin permiso de contactos se dice que hay contacto, no quién es."""
    contacto = None
    if identidad.contacto_id:
        ve = permisos.puede(usuario, "contactos.ver")
        contacto = {"id": identidad.contacto_id, "nombre": identidad.contacto.nombre if ve else None}
    return {
        "id": identidad.pk, "bandeja": identidad.bandeja_id, "id_externo": identidad.id_externo,
        "nombre": identidad.nombre_visible, "telefono": identidad.telefono, "correo": identidad.correo,
        "contacto": contacto, "contaminado": True,
    }  # fmt: skip


def resumen_conversacion(c: Conversacion, usuario) -> dict:
    return {
        "id": c.pk, "bandeja": {"id": c.bandeja_id, "nombre": c.bandeja.nombre, "canal": c.bandeja.canal},
        "identidad": resumen_identidad(c.identidad, usuario), "hilo_externo": c.hilo_externo, "estado": c.estado,
        "asignado_a": _persona(c.asignado_a), "con_bot": c.con_bot, "sin_leer": c.sin_leer,
        "ultimo_entrante_en": _momento(c.ultimo_entrante_en), "ultimo_saliente_en": _momento(c.ultimo_saliente_en),
        "ultima_actividad_en": _momento(c.ultima_actividad_en),
    }  # fmt: skip


def resumen_adjunto(fila: AdjuntoDeMensaje) -> dict:
    return {
        "id": fila.pk, "nombre": fila.nombre, "mime": fila.mime, "estado": fila.estado, "error": fila.error,
        "adjunto_id": fila.adjunto_id,
    }  # fmt: skip


def resumen_mensaje(m: Mensaje) -> dict:
    return {
        "id": m.pk, "conversacion": m.conversacion_id, "direccion": m.direccion, "tipo": m.tipo, "cuerpo": m.cuerpo,
        "plantilla": m.plantilla, "estado": m.estado, "error": m.error, "contaminado": m.contaminado,
        "enviado_por": _persona(m.enviado_por), "por_bot": m.por_bot, "momento": _momento(m.momento),
        "id_externo": m.id_externo, "intentos": m.intentos, "adjuntos": [resumen_adjunto(a) for a in m.adjuntos.all()],
    }  # fmt: skip


def _estado(c: Conversacion) -> dict:
    return {"id": c.pk, "estado": c.estado, "asignado_a": c.asignado_a_id, "con_bot": c.con_bot, "sin_leer": c.sin_leer}


def _saliente(m: Mensaje) -> dict:
    """Lo que devuelve una escritura de mensaje: el estado, sin volver a leer texto de terceros."""
    return {"id": m.pk, "conversacion": m.conversacion_id, "direccion": m.direccion, "tipo": m.tipo, "estado": m.estado}


class IdIn(Entrada):
    id: int


# Configuración


class BandejaIn(Entrada):
    """`config` sin secretos: los secretos van en DJANGOM["BANDEJA_CREDENCIALES"] y aquí solo su nombre, `credencial`."""

    nombre: str = Field(min_length=1, max_length=120)
    canal: str = Field(min_length=1, max_length=40)
    config: dict = Field(default_factory=dict)
    credencial: str = Field("", max_length=80)
    bot_id: int | None = None
    agentes: list[int] = Field(default_factory=list, max_length=500)
    activa: bool = True


class EditarBandejaIn(Entrada):
    id: int
    nombre: str | None = Field(None, min_length=1, max_length=120)
    config: dict | None = None
    credencial: str | None = Field(None, max_length=80)
    bot_id: int | None = None
    agentes: list[int] | None = Field(None, max_length=500)
    activa: bool | None = None


@accion("bandeja.crear_bandeja", permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, entrada=BandejaIn,
        evento="bandeja.bandeja_creada", servicio=servicios.crear_bandeja)  # fmt: skip
def crear_bandeja(usuario, datos: BandejaIn):
    """Da de alta una cuenta de un canal instalado. La URL de su webhook sale en `webhook`."""
    bandeja = servicios.crear_bandeja(usuario, **datos.model_dump())
    return {**resumen_bandeja(bandeja), "webhook": _webhook(bandeja)}


@accion("bandeja.editar_bandeja", permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, entrada=EditarBandejaIn,
        modelo=Bandeja, evento="bandeja.bandeja_editada", servicio=servicios.editar_bandeja)  # fmt: skip
def editar_bandeja(usuario, bandeja: Bandeja, datos: EditarBandejaIn):
    """Cambia solo lo que venga. `bot_id` en null le quita el bot. El canal no se cambia."""
    cambios = {c: getattr(datos, c) for c in datos.model_fields_set if c != "id"}
    for campo in ("nombre", "activa", "credencial"):
        if campo in cambios and cambios[campo] is None:
            raise ValidationError({campo: "Este campo no admite null."})
    return resumen_bandeja(servicios.editar_bandeja(usuario, bandeja, cambios))


@accion("bandeja.bandejas", permiso=VER, efecto=Efecto.LEE, entrada=PaginaIn)
def bandejas(usuario, datos: PaginaIn):
    """Las bandejas que ve el usuario."""
    filas, pagina = paginar(permisos.visibles(usuario, Bandeja), datos)
    return {**pagina, "bandejas": [resumen_bandeja(b) for b in filas]}


@accion("bandeja.bandeja", permiso=VER, efecto=Efecto.LEE, entrada=IdIn, modelo=Bandeja)
def bandeja(usuario, b: Bandeja, datos: IdIn):
    """Una bandeja con sus capacidades, su configuración y sus agentes. Los secretos no salen nunca."""
    detalle = {**resumen_bandeja(b), "config": b.config, "credencial": b.credencial, "webhook": _webhook(b)}
    detalle["agentes"] = [_persona(p) for p in servicios.agentes_de(b)]
    try:
        detalle["capacidades"] = canales.de_bandeja(b).capacidades.a_dict()
    except canales.CanalDesconocido:
        detalle["capacidades"] = None
    return detalle


@accion("bandeja.agentes", permiso=VER, efecto=Efecto.LEE, entrada=IdIn, modelo=Bandeja, servicio=servicios.agentes_de)
def agentes(usuario, b: Bandeja, datos: IdIn):
    """Las personas a las que se le puede asignar una conversación de esta bandeja."""
    return {"agentes": [_persona(p) for p in servicios.agentes_de(b)]}


@accion("bandeja.canales", permiso=VER, efecto=Efecto.LEE)
def canales_instalados(usuario, datos):
    """Los canales instalados en este CRM, con sus capacidades."""
    return {"canales": [{"slug": slug, "nombre": c.nombre or slug, "capacidades": c.capacidades.a_dict()}
                         for slug, c in sorted(canales.disponibles().items())]}  # fmt: skip


@accion("bandeja.ping", permiso=ADMINISTRAR, efecto=Efecto.LEE, entrada=IdIn, modelo=Bandeja, externa=True,
        errores=(canales.CanalDesconocido,))  # fmt: skip
def ping(usuario, b: Bandeja, datos: IdIn):
    """Le pregunta al canal si la cuenta está viva. Una falla es una respuesta, no un error."""
    canal = canales.de_bandeja(b)
    try:
        salud = canal.ping(b)
    except Exception as error:  # noqa: BLE001 - un canal caído es justo lo que esta acción averigua
        salud = canales.Salud(False, str(error))
    return {"ok": salud.ok, "detalle": salud.detalle}


# Conversaciones


class ConversacionesIn(PeriodoIn, PaginaIn):
    bandeja_id: int | None = None
    estado: Estado | None = None
    asignado: int | Literal["yo", "nadie"] | None = None
    contacto_id: int | None = None
    q: str = Field("", max_length=200)


class ConversacionIn(Entrada):
    id: int
    mensajes: int = Field(50, ge=1, le=TOPE_MENSAJES, description="Cuántos de los últimos mensajes traer.")


class BuscarIn(PaginaIn):
    q: str = Field(min_length=1, max_length=200)
    bandeja_id: int | None = None


@accion("bandeja.conversaciones", permiso=VER, efecto=Efecto.LEE, entrada=ConversacionesIn)
def conversaciones(usuario, datos: ConversacionesIn):
    """Las conversaciones que ve el usuario, de la más reciente a la más vieja. `asignado`: un id, «yo» o «nadie». `q`
    busca en la persona y en los mensajes. El periodo es sobre la última actividad; sin él, cualquier fecha."""
    periodo, aviso = periodo_y_aviso(datos.parametros(), timezone.localdate(), defecto=None)
    qs = consultas.conversaciones(usuario, bandeja_id=datos.bandeja_id, estado=datos.estado, asignado=datos.asignado,
                                  contacto_id=datos.contacto_id, q=datos.q, periodo=periodo)  # fmt: skip
    filas, pagina = paginar(qs, datos)
    if filas:
        contexto.contaminar()
    return {**pagina, "aviso": aviso, "conversaciones": [resumen_conversacion(c, usuario) for c in filas]}


class EsperandoIn(PeriodoIn, PaginaIn):
    bandeja_id: int | None = None


class SinActividadIn(PaginaIn):
    antes_de: date = Field(description="Sin mensajes ni cambios desde antes de esta fecha.")
    bandeja_id: int | None = None
    estado: Estado | None = None


def _lista(usuario, qs, datos, aviso=None) -> dict:
    filas, pagina = paginar(qs, datos)
    if filas:
        contexto.contaminar()
    return {**pagina, "aviso": aviso, "conversaciones": [resumen_conversacion(c, usuario) for c in filas]}


@accion("bandeja.esperando_respuesta", permiso=VER, efecto=Efecto.LEE, entrada=EsperandoIn)
def esperando_respuesta(usuario, datos: EsperandoIn):
    """Las conversaciones que le deben respuesta a la persona (su último mensaje no tiene contestación), de la que lleva
    más esperando a la más reciente. El periodo es sobre el último mensaje entrante; sin él, cualquier fecha."""
    periodo, aviso = periodo_y_aviso(datos.parametros(), timezone.localdate(), defecto=None)
    return _lista(usuario, consultas.esperando_respuesta(usuario, periodo=periodo, bandeja_id=datos.bandeja_id), datos,
                  aviso)  # fmt: skip


@accion("bandeja.sin_actividad", permiso=VER, efecto=Efecto.LEE, entrada=SinActividadIn)
def sin_actividad(usuario, datos: SinActividadIn):
    """Las conversaciones sin mensajes ni cambios desde antes de `antes_de`, la más olvidada primero."""
    qs = consultas.sin_actividad(usuario, antes_de=datos.antes_de, bandeja_id=datos.bandeja_id, estado=datos.estado)
    return _lista(usuario, qs, datos)


@accion("bandeja.conversacion", permiso=VER, efecto=Efecto.LEE, entrada=ConversacionIn, modelo=Conversacion,
        errores=(canales.CanalDesconocido,))  # fmt: skip
def conversacion(usuario, c: Conversacion, datos: ConversacionIn):
    """Una conversación con sus últimos mensajes y lo que hoy se le puede mandar."""
    contexto.contaminar()
    return {
        **resumen_conversacion(c, usuario),
        "opciones": servicios.opciones_de_envio(c),
        "mensajes": [resumen_mensaje(m) for m in consultas.ultimos_mensajes(c, datos.mensajes)],
    }


@accion("bandeja.opciones_de_envio", permiso=VER, efecto=Efecto.LEE, entrada=IdIn, modelo=Conversacion,
        errores=(canales.CanalDesconocido,), servicio=servicios.opciones_de_envio)  # fmt: skip
def opciones_de_envio(usuario, c: Conversacion, datos: IdIn):
    """Capacidades del canal, estado de la ventana de respuesta y plantillas: consultar antes de `bandeja.responder`."""
    return servicios.opciones_de_envio(c)


@accion("bandeja.buscar", permiso=VER, efecto=Efecto.LEE, entrada=BuscarIn)
def buscar(usuario, datos: BuscarIn):
    """Mensajes con todas las palabras de `q`, sin acentos ni mayúsculas."""
    filas, pagina = paginar(consultas.buscar_mensajes(usuario, datos.q, bandeja_id=datos.bandeja_id), datos)
    if filas:
        contexto.contaminar()
    return {**pagina, "mensajes": [resumen_mensaje(m) for m in filas]}


# Responder


class PlantillaIn(Entrada):
    nombre: str = Field(min_length=1, max_length=200)
    idioma: str = Field("", max_length=20)
    variables: dict = Field(default_factory=dict)


class ResponderIn(Entrada):
    """Texto, archivos, plantilla o una combinación que admita el canal. `id_respuesta_a`: id externo del mensaje citado."""

    id: int
    texto: str = Field("", max_length=65536)
    archivos: list[ArchivoIn] = Field(default_factory=list, max_length=20)
    plantilla: PlantillaIn | None = None
    id_respuesta_a: str = Field("", max_length=255)


class IniciarIn(Entrada):
    id: int = Field(description="La bandeja.")
    id_externo: str = Field(min_length=1, max_length=255, description="La persona en el canal.")
    texto: str = Field("", max_length=65536)
    plantilla: PlantillaIn | None = None
    nombre: str = Field("", max_length=200)
    contacto_id: int | None = None


def _plantilla(p: PlantillaIn | None) -> dict | None:
    return None if p is None else p.model_dump()


def _contacto(usuario, pk: int | None) -> Contacto | None:
    if pk is None:
        return None
    contacto = permisos.visibles(usuario, Contacto).filter(pk=pk).first()
    if contacto is None or not permisos.puede(usuario, "contactos.ver"):
        raise ValidationError({"contacto_id": "Ese contacto no existe."})
    return contacto


@accion("bandeja.responder", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=ResponderIn, modelo=Conversacion,
        evento="bandeja.respondida", externa=True, errores=(canales.CanalDesconocido,),
        servicio=servicios.responder)  # fmt: skip
def responder(usuario, c: Conversacion, datos: ResponderIn):
    """Manda un mensaje por el canal: queda en cola y sale al confirmar. Si el bot la atendía, se calla; si nadie la
    tenía, se la asigna quien responde. Con la ventana cerrada solo cabe una plantilla."""
    mensaje = servicios.responder(usuario, c, datos.texto, archivos=[_archivo(a) for a in datos.archivos],
                                  plantilla=_plantilla(datos.plantilla), id_respuesta_a=datos.id_respuesta_a)  # fmt: skip
    return _saliente(mensaje)


@accion("bandeja.iniciar", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=IniciarIn, modelo=Bandeja,
        evento="bandeja.iniciada", externa=True, errores=(canales.CanalDesconocido,),
        servicio=servicios.iniciar)  # fmt: skip
def iniciar(usuario, b: Bandeja, datos: IniciarIn):
    """Le escribe primero a alguien, si el canal lo permite (`capacidades.iniciar_conversacion`)."""
    if not (datos.texto.strip() or datos.plantilla):
        raise ValidationError({"texto": "Escribe un mensaje o elige una plantilla."})
    mensaje = servicios.iniciar(usuario, b, datos.id_externo, texto=datos.texto, plantilla=_plantilla(datos.plantilla),
                                nombre=datos.nombre, contacto=_contacto(usuario, datos.contacto_id))  # fmt: skip
    return _saliente(mensaje)


class NotaIn(Entrada):
    id: int
    texto: str = Field(min_length=1, max_length=8000)


@accion("bandeja.anotar", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=NotaIn, modelo=Conversacion,
        evento="bandeja.nota_agregada", servicio=servicios.anotar)  # fmt: skip
def anotar(usuario, c: Conversacion, datos: NotaIn):
    """Nota interna: la ve el equipo, nunca sale al canal."""
    return _saliente(servicios.anotar(usuario, c, datos.texto))


@accion("bandeja.reintentar", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=IdIn, modelo=Mensaje,
        evento="bandeja.reintentado", externa=True, errores=(canales.CanalDesconocido,),
        servicio=servicios.reintentar)  # fmt: skip
def reintentar(usuario, m: Mensaje, datos: IdIn):
    """Otra tanda de intentos para un mensaje saliente que falló."""
    return _saliente(servicios.reintentar(usuario, m))


# Atender


class AsignarIn(Entrada):
    id: int
    usuario_id: int | None = Field(description="La persona, o null para dejarla sin asignar.")


class EstadoIn(Entrada):
    id: int
    estado: Estado


class LigarIn(Entrada):
    id: int = Field(description="La identidad de canal.")
    contacto_id: int | None = Field(description="El contacto, o null para desligarla.")


@accion("bandeja.asignar", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=AsignarIn, modelo=Conversacion,
        evento="bandeja.asignada", servicio=servicios.asignar)  # fmt: skip
def asignar(usuario, c: Conversacion, datos: AsignarIn):
    """La asigna a un agente de la bandeja (el bot se calla) o la deja sin asignar."""
    destino = None
    if datos.usuario_id is not None:
        destino = get_user_model().objects.filter(pk=datos.usuario_id).first()
        if destino is None:
            raise ValidationError({"usuario_id": "Esa persona no atiende esta bandeja."})
    return _estado(servicios.asignar(usuario, c, destino))


@accion("bandeja.tomar", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=IdIn, modelo=Conversacion,
        evento="bandeja.tomada", servicio=servicios.tomar)  # fmt: skip
def tomar(usuario, c: Conversacion, datos: IdIn):
    """Se la asigna a quien llama; el bot deja de contestar."""
    return _estado(servicios.tomar(usuario, c))


@accion("bandeja.devolver_al_bot", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=IdIn, modelo=Conversacion,
        evento="bandeja.devuelta_al_bot", errores=(canales.CanalDesconocido,), servicio=servicios.devolver_al_bot)  # fmt: skip
def devolver_al_bot(usuario, c: Conversacion, datos: IdIn):
    """Vuelve al bot de la bandeja: contesta desde el siguiente mensaje."""
    return _estado(servicios.devolver_al_bot(usuario, c))


@accion("bandeja.cambiar_estado", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=EstadoIn, modelo=Conversacion,
        evento="bandeja.estado_cambiado", servicio=servicios.cambiar_estado)  # fmt: skip
def cambiar_estado(usuario, c: Conversacion, datos: EstadoIn):
    """Abierta, pendiente o resuelta. Un mensaje nuevo reabre lo resuelto o pendiente."""
    return _estado(servicios.cambiar_estado(usuario, c, datos.estado))


@accion("bandeja.marcar_leida", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=IdIn, modelo=Conversacion,
        evento="bandeja.leida", servicio=servicios.marcar_leida)  # fmt: skip
def marcar_leida(usuario, c: Conversacion, datos: IdIn):
    """Pone en cero lo que está sin leer."""
    return _estado(servicios.marcar_leida(usuario, c))


# Identidades


class IdentidadesIn(PaginaIn):
    bandeja_id: int | None = None
    sin_contacto: bool = False


@accion("bandeja.identidades", permiso=VER, efecto=Efecto.LEE, entrada=IdentidadesIn)
def identidades(usuario, datos: IdentidadesIn):
    """Las personas por canal. `sin_contacto`, las que falta ligar."""
    qs = permisos.visibles(usuario, IdentidadDeCanal.objects.select_related("contacto"))
    if datos.bandeja_id is not None:
        qs = qs.filter(bandeja_id=datos.bandeja_id)
    if datos.sin_contacto:
        qs = qs.filter(contacto__isnull=True)
    filas, pagina = paginar(qs, datos)
    if filas:
        contexto.contaminar()
    return {**pagina, "identidades": [resumen_identidad(i, usuario) for i in filas]}


@accion("bandeja.ligar_contacto", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=LigarIn, modelo=IdentidadDeCanal,
        evento="bandeja.contacto_ligado", errores=(canales.CanalDesconocido,), servicio=servicios.ligar_contacto)  # fmt: skip
def ligar_contacto(usuario, identidad: IdentidadDeCanal, datos: LigarIn):
    """Liga la identidad con un contacto, o la desliga. Lo hace una persona cuando el empate no fue exacto."""
    hecha = servicios.ligar_contacto(usuario, identidad, _contacto(usuario, datos.contacto_id))
    return {"id": hecha.pk, "contacto": hecha.contacto_id}


# Adjuntos


@accion("bandeja.adjunto", permiso=VER, efecto=Efecto.LEE, entrada=IdIn, modelo=AdjuntoDeMensaje)
def adjunto(usuario, fila: AdjuntoDeMensaje, datos: IdIn):
    """Un archivo de un mensaje: `ruta` es su descarga protegida. Su contenido lo mandó un tercero."""
    contexto.contaminar()
    listo = fila.estado == EstadoAdjunto.LISTO and fila.adjunto_id
    return {**resumen_adjunto(fila), "ruta": reverse("djangom_bandeja:adjunto", args=[fila.pk]) if listo else None}


# Tiempo real


class CambiosIn(Entrada):
    """Sin `desde` solo devuelve el `cursor` actual, para empezar a sondear desde ahí."""

    desde: int | None = Field(None, ge=0)
    limite: int = Field(100, ge=1, le=tiempo_real.LOTE)


@accion("bandeja.cambios", permiso=VER, efecto=Efecto.LEE, entrada=CambiosIn)
def cambios(usuario, datos: CambiosIn):
    """Qué conversaciones cambiaron, sin su contenido: lo mismo que el SSE, para quien sondea."""
    if datos.desde is None:
        return {"cursor": tiempo_real.cursor_actual(usuario), "cambios": []}
    filas = tiempo_real.leer(usuario, datos.desde, datos.limite)
    return {"cursor": filas[-1]["id"] if filas else datos.desde, "cambios": filas}


class SuscribirIn(Entrada):
    endpoint: str = Field(min_length=1, max_length=1000, pattern=r"^https://")
    p256dh: str = Field(min_length=1, max_length=200)
    auth: str = Field(min_length=1, max_length=100)


class QuitarPushIn(Entrada):
    endpoint: str = Field(min_length=1, max_length=1000)


@accion("bandeja.clave_push", permiso=VER, efecto=Efecto.LEE)
def clave_push(usuario, datos):
    """La llave pública VAPID con que el navegador se suscribe; vacía, Web Push está apagado."""
    return {"clave": push.clave_publica()}


@accion("bandeja.suscribir_push", permiso=VER, efecto=Efecto.ESCRIBE, entrada=SuscribirIn,
        evento="bandeja.push_suscrito", servicio=servicios.suscribir_push)  # fmt: skip
def suscribir_push(usuario, datos: SuscribirIn):
    """Suscribe este navegador a los avisos de mensajes nuevos."""
    return {"id": servicios.suscribir_push(usuario, **datos.model_dump()).pk}


@accion("bandeja.quitar_push", permiso=VER, efecto=Efecto.ESCRIBE, entrada=QuitarPushIn,
        evento="bandeja.push_quitado", servicio=servicios.quitar_push)  # fmt: skip
def quitar_push(usuario, datos: QuitarPushIn):
    """Quita una suscripción propia."""
    return {"quitadas": servicios.quitar_push(usuario, datos.endpoint)}


# Eventos crudos


class EventosIn(PaginaIn):
    bandeja_id: int | None = None
    pendientes: bool = False


def _resumen_evento(e: EventoEntrante) -> dict:
    return {
        "id": e.pk, "bandeja": e.bandeja_id, "id_evento": e.id_evento, "recibido_en": _momento(e.recibido_en),
        "procesado_en": _momento(e.procesado_en), "intentos": e.intentos, "error": e.error,
    }  # fmt: skip


@accion("bandeja.eventos", permiso=ADMINISTRAR, efecto=Efecto.LEE, entrada=EventosIn)
def eventos(usuario, datos: EventosIn):
    """Los webhooks recibidos, sin su contenido. `pendientes`, los que no se han podido procesar."""
    qs = permisos.visibles(usuario, EventoEntrante).defer("crudo")
    if datos.bandeja_id is not None:
        qs = qs.filter(bandeja_id=datos.bandeja_id)
    if datos.pendientes:
        qs = qs.filter(procesado_en__isnull=True)
    filas, pagina = paginar(qs, datos)
    if filas:
        contexto.contaminar()  # `error` puede citar lo que mandó el tercero
    return {**pagina, "eventos": [_resumen_evento(e) for e in filas]}


@accion("bandeja.evento", permiso=ADMINISTRAR, efecto=Efecto.LEE, entrada=IdIn, modelo=EventoEntrante)
def evento(usuario, e: EventoEntrante, datos: IdIn):
    """Un webhook con su contenido crudo, tal como llegó."""
    contexto.contaminar()
    return {**_resumen_evento(e), "crudo": bytes(e.crudo).decode("utf-8", "replace"), "contaminado": True}


@accion("bandeja.reprocesar_evento", permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, entrada=IdIn,
        modelo=EventoEntrante, evento="bandeja.evento_reprocesado", externa=True,
        servicio=servicios.reprocesar_evento)  # fmt: skip
def reprocesar_evento(usuario, e: EventoEntrante, datos: IdIn):
    """Vuelve a procesar un evento atascado. No duplica mensajes."""
    hecho = servicios.reprocesar_evento(usuario, e)
    return {"id": hecho.pk, "intentos": hecho.intentos}


@accion("bandeja.barrer", permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, externa=True,
        evento="bandeja.barrido")  # fmt: skip
def barrer(usuario, datos):
    """Corre ya el barrido: reintentos vencidos, trabajos perdidos y retención de lo crudo."""
    return mantenimiento.barrer()
