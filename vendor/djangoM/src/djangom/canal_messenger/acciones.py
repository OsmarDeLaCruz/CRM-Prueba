"""Acciones de Messenger, con los permisos y el alcance por bandeja de `bandeja`: lo ajeno responde «no encontrado». Para texto
y archivos dentro de la ventana está `bandeja.responder`; `bandeja.opciones_de_envio` dice cómo está la ventana, y
`canal_messenger.estado`, de quién es el hilo y si cabe HUMAN_AGENT.

Las plantillas las escribe el negocio y el estado de un hilo son ids: leerlos no contamina el contexto. El texto de terceros
entra por las acciones de `bandeja`, con su marca."""

from django.core.exceptions import ImproperlyConfigured
from pydantic import Field

from djangom.acciones import Efecto, Entrada, PaginaIn, accion, paginar
from djangom.adjuntos.acciones import ArchivoIn, _archivo
from djangom.bandeja import canales
from djangom.bandeja.apps import MODULO as BANDEJA
from djangom.bandeja.models import AdjuntoDeMensaje, Bandeja, Conversacion
from djangom.meta import graph, tokens

from . import plantillas, servicios

VER = f"{BANDEJA}.ver"
EDITAR = f"{BANDEJA}.editar"
ADMINISTRAR = f"{BANDEJA}.administrar"
ERRORES = (graph.ErrorGraph, tokens.CuentaDesconocida, tokens.LlaveInvalida, ImproperlyConfigured)

SIN_ACCION = {
    "exigir_canal": "regla interna de cada acción de este módulo",
}


def _saliente(m) -> dict:
    return {"id": m.pk, "conversacion": m.conversacion_id, "tipo": m.tipo, "estado": m.estado}


class ConectarIn(Entrada):
    id: int = Field(description="La bandeja.")
    page_id: str = Field(pattern=r"^\d{1,64}$")
    cuenta: str = Field(min_length=1, max_length=80, description="La clave de la cuenta de Meta con el token de Página.")
    agente_humano: bool = Field(False, description="La app ya tiene de Meta el permiso Human Agent.")


class IdIn(Entrada):
    id: int


class PlantillasIn(PaginaIn):
    id: int = Field(description="La bandeja.")
    estado: str | None = Field(None, max_length=30, description="Como lo dice Meta: APPROVED, REJECTED…")
    nombre: str | None = Field(None, max_length=200)


class EnviarPlantillaIn(Entrada):
    id: int = Field(description="La conversación.")
    nombre: str = Field(min_length=1, max_length=200)
    idioma: str = Field("", max_length=20)
    variables: dict = Field(default_factory=dict, description="Por nombre o por posición («1»); {\"encabezado\": {...}}.")


class ResponderPersonaIn(Entrada):
    id: int = Field(description="La conversación.")
    texto: str = Field("", max_length=65536)
    archivos: list[ArchivoIn] = Field(default_factory=list, max_length=1)
    id_respuesta_a: str = Field("", max_length=255)


@accion("canal_messenger.conectar", permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, entrada=ConectarIn, modelo=Bandeja,
        evento="canal_messenger.conectada", servicio=servicios.conectar)  # fmt: skip
def conectar(usuario, b: Bandeja, datos: ConectarIn):
    """Liga la bandeja a su Página y su token. Lo que Meta mandó antes para esa Página entra ahora."""
    hecha = servicios.conectar(usuario, b, page_id=datos.page_id, cuenta=datos.cuenta, agente_humano=datos.agente_humano)
    return {"id": hecha.pk, "config": hecha.config, "credencial": hecha.credencial}


@accion("canal_messenger.suscribir", permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, entrada=IdIn, modelo=Bandeja,
        evento="canal_messenger.suscrita", externa=True, errores=ERRORES, servicio=servicios.suscribir)  # fmt: skip
def suscribir(usuario, b: Bandeja, datos: IdIn):
    """Suscribe la Página a los campos del webhook que lee este canal."""
    return servicios.suscribir(usuario, b)


@accion("canal_messenger.estado", permiso=VER, efecto=Efecto.LEE, entrada=IdIn, modelo=Conversacion, servicio=servicios.estado,
        errores=(canales.CanalDesconocido,))  # fmt: skip
def estado(usuario, c: Conversacion, datos: IdIn):
    """Ventana, de quién es el hilo y si una persona puede usar HUMAN_AGENT."""
    return servicios.estado(c)


@accion("canal_messenger.revisar_hilo", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=IdIn, modelo=Conversacion,
        evento="canal_messenger.hilo_revisado", externa=True, errores=ERRORES, servicio=servicios.revisar_hilo)  # fmt: skip
def revisar_hilo(usuario, c: Conversacion, datos: IdIn):
    """Pregunta a Meta de quién es el hilo y lo anota. No toma el control."""
    return servicios.revisar_hilo(usuario, c)


@accion("canal_messenger.responder_como_persona", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=ResponderPersonaIn,
        modelo=Conversacion, evento="canal_messenger.respondida_como_persona", externa=True,
        errores=(canales.CanalDesconocido,), servicio=servicios.responder_como_persona)  # fmt: skip
def responder_como_persona(usuario, c: Conversacion, datos: ResponderPersonaIn):
    """Con la ventana cerrada, HUMAN_AGENT dentro de sus 7 días. Solo desde la pantalla de una persona: una vía de agente
    recibe rechazo, porque esta etiqueta es para quien responde a mano."""
    return _saliente(servicios.responder_como_persona(usuario, c, datos.texto, archivos=[_archivo(a) for a in datos.archivos],
                                                      id_respuesta_a=datos.id_respuesta_a))  # fmt: skip


@accion("canal_messenger.plantillas", permiso=VER, efecto=Efecto.LEE, entrada=PlantillasIn, modelo=Bandeja)
def lista_plantillas(usuario, b: Bandeja, datos: PlantillasIn):
    """Las plantillas de esta Página, con lo que piden. Solo se manda una UTILITY aprobada."""
    servicios.exigir_canal(b)
    qs = plantillas.de_bandeja(b)
    if datos.estado:
        qs = qs.filter(estado=datos.estado)
    if datos.nombre:
        qs = qs.filter(nombre=datos.nombre)
    filas, pagina = paginar(qs, datos)
    return {**pagina, "plantillas": [plantillas.resumen(f) for f in filas]}


@accion("canal_messenger.sincronizar_plantillas", permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, entrada=IdIn,
        modelo=Bandeja, evento="canal_messenger.plantillas_sincronizadas", externa=True, errores=ERRORES,
        servicio=servicios.sincronizar_plantillas)  # fmt: skip
def sincronizar_plantillas(usuario, b: Bandeja, datos: IdIn):
    """Trae la lista completa de Meta. Lo que ya no aparece queda como eliminado."""
    return servicios.sincronizar_plantillas(usuario, b)


@accion("canal_messenger.enviar_plantilla", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=EnviarPlantillaIn,
        modelo=Conversacion, evento="canal_messenger.plantilla_enviada", externa=True,
        servicio=servicios.enviar_plantilla)  # fmt: skip
def enviar_plantilla(usuario, c: Conversacion, datos: EnviarPlantillaIn):
    """Manda una plantilla utility aprobada, revisada antes de entrar a la cola. Lo único que cabe tras los 7 días."""
    return _saliente(servicios.enviar_plantilla(usuario, c, datos.nombre, datos.idioma, datos.variables))


@accion("canal_messenger.redescargar_adjunto", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=IdIn, modelo=AdjuntoDeMensaje,
        evento="canal_messenger.adjunto_redescargado", externa=True, servicio=servicios.redescargar_adjunto)  # fmt: skip
def redescargar_adjunto(usuario, fila: AdjuntoDeMensaje, datos: IdIn):
    """Vuelve a intentar un medio cuya descarga se agotó."""
    hecha = servicios.redescargar_adjunto(usuario, fila)
    return {"id": hecha.pk, "estado": hecha.estado, "intentos": hecha.intentos}
