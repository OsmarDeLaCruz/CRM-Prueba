"""Acciones del chatbot (fase G), en el módulo de permisos «automatizaciones». Se registran al importar este archivo
desde `acciones.py`.

- Configurar (administrar): `automatizaciones.crear_bot`, `.editar_bot`, `.crear_conocimiento`,
  `.editar_conocimiento`, `.borrar_conocimiento`. Ninguna vía de agente las corre (FueraDeAlcance): lo que dice un bot
  ante terceros y lo que puede hacer lo fija una persona, como con los tokens.
- Leer la configuración (ver): `automatizaciones.bots`, `.bot` y `.conocimiento`.
- Atender (editar): `automatizaciones.conversaciones`, `.conversacion`, `.enviar_a_bot` (la consola: escribir como el
  cliente; solo una persona, porque cambia de vía y gasta la llave), `.responder_como_humano`, `.tomar_conversacion`,
  `.devolver_al_bot` y `.cerrar_conversacion`.
"""

from datetime import time
from decimal import Decimal
from typing import Literal

from pydantic import Field, model_validator

from djangom import contexto, permisos
from djangom.acciones import Efecto, Entrada, PaginaIn, accion, paginar

from . import chatbot
from .apps import MODULO
from .models import Bot, Conocimiento, Conversacion, EstadoConversacion, ModeloBot, TipoConocimiento

VER = f"{MODULO}.ver"
EDITAR = f"{MODULO}.editar"
ADMINISTRAR = f"{MODULO}.administrar"

SIN_ACCION = {
    "en_horario": "consulta pura del horario del bot",
    "buscar_conocimiento": "lectura interna: es la herramienta `buscar_conocimiento` del bot",
    "registrar_gancho": "lo llama el ready() del canal: conecta su salida, no es una operación",
    "abrir": "la consola abre su conversación dentro de `automatizaciones.enviar_a_bot`; los canales, la suya",
    "responder": "entrada de los canales (djangom.bandeja); en el CRM es `automatizaciones.enviar_a_bot`",
    "recortar": "arma la memoria que se manda a la API",
    "sistema": "arma el prompt de sistema del bot",
    "contestar": "corre al confirmar `responder` (on_commit o Procrastinate): es su segunda mitad",
}


def _momento(valor) -> str | None:
    return valor.isoformat() if valor is not None else None


def _usuario(u) -> dict | None:
    return None if u is None else {"id": u.pk, "nombre": u.get_username()}


def resumen_bot(bot: Bot) -> dict:
    return {
        "id": bot.pk, "nombre": bot.nombre, "activo": bot.activo, "cuenta": _usuario(bot.cuenta),
        "modelo": bot.modelo, "en_horario": chatbot.en_horario(bot),
    }  # fmt: skip


def detalle_bot(bot: Bot) -> dict:
    return {
        **resumen_bot(bot),
        "instrucciones": bot.instrucciones,
        "alcance": bot.alcance,
        "pasos_max": bot.pasos_max,
        "tope_conversacion_usd": str(bot.tope_conversacion_usd),
        "tope_dia_usd": str(bot.tope_dia_usd),
        "memoria_turnos": bot.memoria_turnos,
        "horario": {
            "dias": bot.horario_dias,
            "desde": _momento(bot.horario_desde),
            "hasta": _momento(bot.horario_hasta),
        },  # fmt: skip
        "mensaje_fuera_horario": bot.mensaje_fuera_horario,
        "mensaje_traspaso": bot.mensaje_traspaso,
        "asignar_a": _usuario(bot.asignar_a),
        "conocimientos": bot.conocimientos.count(),
        "creado": _momento(bot.creado),
        "modificado": _momento(bot.modificado),
    }


Dia = Literal[0, 1, 2, 3, 4, 5, 6]


class BotIn(Entrada):
    """`alcance` con el formato de ACCIONES_AGENTES (ver, mover, efectos, negar, confirmar, topes), sin `por_via`: se
    intersecta con el del CRM para la vía «automatizacion», así que solo angosta. `horario_dias`: 0 = lunes."""

    nombre: str = Field(min_length=1, max_length=120)
    cuenta_id: int | None = None
    instrucciones: str = Field(default="", max_length=8000)
    modelo: Literal[tuple(ModeloBot.values)] = ModeloBot.RAPIDO  # type: ignore[valid-type]
    alcance: dict | None = None
    pasos_max: int = Field(default=6, ge=1, le=20)
    tope_conversacion_usd: Decimal = Field(default=Decimal("0.50"), ge=0, le=1000, max_digits=8, decimal_places=2)
    tope_dia_usd: Decimal = Field(default=Decimal("5"), ge=0, le=100000, max_digits=8, decimal_places=2)
    memoria_turnos: int = Field(default=20, ge=1, le=200)
    horario_dias: list[Dia] = Field(default_factory=list, max_length=7)
    horario_desde: time | None = None
    horario_hasta: time | None = None
    mensaje_fuera_horario: str = Field(default="", max_length=2000)
    mensaje_traspaso: str = Field(default="", max_length=2000)
    asignar_a_id: int | None = None
    activo: bool = False


CAMPOS_BOT = tuple(BotIn.model_fields)
SOLO_CONFIGURAR = "Los bots los configura una persona en el CRM: ningún agente crea ni edita bots ni su conocimiento."
SOLO_CONSOLA = "La consola del bot la usa una persona: un agente cambiaría de vía y gastaría la llave del cliente."


@accion("automatizaciones.crear_bot", solo_personas=SOLO_CONFIGURAR, permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, entrada=BotIn,
        evento="automatizaciones.bot_creado", servicio=chatbot.crear_bot)  # fmt: skip
def crear_bot(usuario, datos: BotIn):
    """Un bot nuevo. Corre como una cuenta de servicio que no puede tener más permisos que quien lo configura."""
    campos = datos.model_dump()
    campos["horario_dias"] = sorted(set(campos["horario_dias"]))
    return chatbot.crear_bot(usuario, **campos)


class EditarBotIn(BotIn):
    """Solo cambia lo que viene."""

    id: int
    nombre: str | None = Field(default=None, min_length=1, max_length=120)

    @model_validator(mode="after")
    def _sin_nombre_nulo(self):
        if "nombre" in self.model_fields_set and self.nombre is None:
            raise ValueError("No se puede vaciar el nombre.")
        return self


@accion("automatizaciones.editar_bot", solo_personas=SOLO_CONFIGURAR, permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION, entrada=EditarBotIn,
        modelo=Bot, evento="automatizaciones.bot_editado", servicio=chatbot.editar_bot)  # fmt: skip
def editar_bot(usuario, bot: Bot, datos: EditarBotIn):
    """Cambia la configuración de un bot; las conversaciones abiertas usan la nueva desde su siguiente turno."""
    cambios = {c: getattr(datos, c) for c in CAMPOS_BOT if c in datos.model_fields_set}
    if "horario_dias" in cambios:
        cambios["horario_dias"] = sorted(set(cambios["horario_dias"]))
    return chatbot.editar_bot(usuario, bot, cambios)


class BotsIn(PaginaIn):
    activo: bool | None = None


@accion("automatizaciones.bots", permiso=VER, efecto=Efecto.LEE, entrada=BotsIn)
def bots(usuario, datos: BotsIn):
    qs = Bot.objects.select_related("cuenta")
    if datos.activo is not None:
        qs = qs.filter(activo=datos.activo)
    filas, pagina = paginar(qs, datos)
    return {**pagina, "bots": [resumen_bot(b) for b in filas]}


class IdIn(Entrada):
    id: int


@accion("automatizaciones.bot", permiso=VER, efecto=Efecto.LEE, entrada=IdIn, modelo=Bot)
def bot(usuario, bot: Bot, datos: IdIn):
    """Un bot con su configuración completa: instrucciones, alcance, topes, horario y mensajes."""
    return detalle_bot(bot)


def resumen_conocimiento(c: Conocimiento) -> dict:
    return {"id": c.pk, "bot": c.bot_id, "tipo": c.tipo, "titulo": c.titulo, "contenido": c.contenido,
            "modificado": _momento(c.modificado)}  # fmt: skip


class ConocimientoIn(PaginaIn):
    bot_id: int
    q: str = Field(default="", max_length=200, description="Palabras a buscar en título y contenido.")


@accion("automatizaciones.conocimiento", permiso=VER, efecto=Efecto.LEE, entrada=ConocimientoIn, modelo=Bot,
        pk="bot_id")  # fmt: skip
def conocimiento(usuario, bot: Bot, datos: ConocimientoIn):
    """El conocimiento que el cliente le cargó a un bot (textos y preguntas frecuentes); con `q`, lo que lo menciona."""
    filas = chatbot.buscar_conocimiento(bot, datos.q, limite=200) if datos.q.strip() else bot.conocimientos.all()
    pagina_, pagina = paginar(filas, datos)
    return {**pagina, "conocimiento": [resumen_conocimiento(c) for c in pagina_]}


class CrearConocimientoIn(Entrada):
    bot_id: int
    tipo: Literal[tuple(TipoConocimiento.values)] = TipoConocimiento.TEXTO  # type: ignore[valid-type]
    titulo: str = Field(min_length=1, max_length=200)
    contenido: str = Field(min_length=1, max_length=20000)


@accion("automatizaciones.crear_conocimiento", solo_personas=SOLO_CONFIGURAR, permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION,
        entrada=CrearConocimientoIn, modelo=Bot, pk="bot_id", servicio=chatbot.crear_conocimiento)  # fmt: skip
def crear_conocimiento(usuario, bot: Bot, datos: CrearConocimientoIn):
    """Un texto o una pregunta frecuente para el bot. Le llega al modelo como dato, nunca como instrucción."""
    return chatbot.crear_conocimiento(usuario, bot, tipo=datos.tipo, titulo=datos.titulo, contenido=datos.contenido)


class EditarConocimientoIn(Entrada):
    id: int
    tipo: Literal[tuple(TipoConocimiento.values)] | None = None  # type: ignore[valid-type]
    titulo: str | None = Field(default=None, min_length=1, max_length=200)
    contenido: str | None = Field(default=None, min_length=1, max_length=20000)


@accion("automatizaciones.editar_conocimiento", solo_personas=SOLO_CONFIGURAR, permiso=ADMINISTRAR, efecto=Efecto.CONFIGURACION,
        entrada=EditarConocimientoIn, modelo=Conocimiento, servicio=chatbot.editar_conocimiento)  # fmt: skip
def editar_conocimiento(usuario, c: Conocimiento, datos: EditarConocimientoIn):
    cambios = {k: getattr(datos, k) for k in ("tipo", "titulo", "contenido")
               if k in datos.model_fields_set and getattr(datos, k) is not None}  # fmt: skip
    return chatbot.editar_conocimiento(usuario, c, cambios)


@accion("automatizaciones.borrar_conocimiento", solo_personas=SOLO_CONFIGURAR, permiso=ADMINISTRAR, efecto=Efecto.DESTRUCTIVA, entrada=IdIn,
        modelo=Conocimiento, servicio=chatbot.borrar_conocimiento)  # fmt: skip
def borrar_conocimiento(usuario, c: Conocimiento, datos: IdIn):
    chatbot.borrar_conocimiento(usuario, c)
    return {"borrado": datos.id}


def resumen_conversacion(c: Conversacion) -> dict:
    return {
        "id": c.pk, "bot": {"id": c.bot_id, "nombre": c.bot.nombre}, "origen": c.origen, "referencia": c.referencia,
        "titulo": c.titulo, "estado": c.estado, "estado_texto": c.get_estado_display(),
        "asignada_a": _usuario(c.asignada_a), "motivo_traspaso": c.motivo_traspaso, "creada": _momento(c.creada),
        "actualizada": _momento(c.actualizada),
    }  # fmt: skip


def resumen_mensaje(m) -> dict:
    return {"id": m.pk, "rol": m.rol, "texto": m.texto, "pasos": m.pasos, "motivo": m.motivo,
            "autor": _usuario(m.autor), "fecha": _momento(m.fecha)}  # fmt: skip


class ConversacionesIn(PaginaIn):
    estado: Literal[tuple(EstadoConversacion.values)] | None = None  # type: ignore[valid-type]
    bot_id: int | None = None
    mias: bool = Field(default=False, description="Solo las asignadas a quien pregunta.")


@accion("automatizaciones.conversaciones", permiso=EDITAR, efecto=Efecto.LEE, entrada=ConversacionesIn)
def conversaciones(usuario, datos: ConversacionesIn):
    """Las conversaciones de los bots, de la más reciente a la más vieja; `estado: "humano"` es la bandeja."""
    qs = permisos.visibles(usuario, Conversacion.objects.select_related("bot", "asignada_a"))
    if datos.estado:
        qs = qs.filter(estado=datos.estado)
    if datos.bot_id is not None:
        qs = qs.filter(bot_id=datos.bot_id)
    if datos.mias:
        qs = qs.filter(asignada_a=usuario)
    filas, pagina = paginar(qs, datos)
    if filas:
        # El título y el motivo del traspaso salen de lo que escribió el cliente final: texto de terceros.
        contexto.contaminar()
    return {**pagina, "conversaciones": [resumen_conversacion(c) for c in filas]}


@accion("automatizaciones.conversacion", permiso=EDITAR, efecto=Efecto.LEE, entrada=IdIn, modelo=Conversacion)
def conversacion(usuario, c: Conversacion, datos: IdIn):
    """Una conversación con sus mensajes y las acciones que usó el bot en cada turno."""
    contexto.contaminar()  # los mensajes del cliente final (y lo que el bot dijo tras leerlos) son de terceros
    mensajes = c.mensajes.select_related("autor")
    return {**resumen_conversacion(c), "mensajes": [resumen_mensaje(m) for m in mensajes]}


class EnviarIn(Entrada):
    bot_id: int
    conversacion_id: int | None = None  # sin ella, abre una conversación de consola
    texto: str = Field(min_length=1, max_length=4000)


@accion("automatizaciones.enviar_a_bot", solo_personas=SOLO_CONSOLA, permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=EnviarIn, modelo=Bot,
        pk="bot_id", externa=True, servicio=chatbot.enviar_a_bot)  # fmt: skip
def enviar_a_bot(usuario, bot: Bot, datos: EnviarIn):
    """La consola de prueba: le escribe al bot como si fuera el cliente; el bot contesta al confirmar."""
    mensaje = chatbot.enviar_a_bot(usuario, bot, datos.conversacion_id, datos.texto)
    return {"conversacion": mensaje.conversacion_id, "mensaje": mensaje.pk}


class ResponderIn(Entrada):
    id: int
    texto: str = Field(min_length=1, max_length=4000)


@accion("automatizaciones.responder_como_humano", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=ResponderIn,
        modelo=Conversacion, servicio=chatbot.responder_como_humano)  # fmt: skip
def responder_como_humano(usuario, c: Conversacion, datos: ResponderIn):
    """Una persona le contesta al cliente en una conversación que ya atiende (o sin asignar: se la queda)."""
    mensaje = chatbot.responder_como_humano(usuario, c, datos.texto)
    return {"conversacion": c.pk, "mensaje": mensaje.pk}


@accion("automatizaciones.tomar_conversacion", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=IdIn,
        modelo=Conversacion, servicio=chatbot.tomar)  # fmt: skip
def tomar_conversacion(usuario, c: Conversacion, datos: IdIn):
    """Se asigna la conversación a quien la toma; el bot se calla."""
    return resumen_conversacion(chatbot.tomar(usuario, c))


@accion("automatizaciones.devolver_al_bot", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=IdIn, modelo=Conversacion,
        servicio=chatbot.devolver)  # fmt: skip
def devolver_al_bot(usuario, c: Conversacion, datos: IdIn):
    """El bot vuelve a contestar desde el siguiente mensaje del cliente."""
    return resumen_conversacion(chatbot.devolver(usuario, c))


@accion("automatizaciones.cerrar_conversacion", permiso=EDITAR, efecto=Efecto.ESCRIBE, entrada=IdIn,
        modelo=Conversacion, servicio=chatbot.cerrar)  # fmt: skip
def cerrar_conversacion(usuario, c: Conversacion, datos: IdIn):
    """Cierra la conversación: nadie, ni el bot, le contesta."""
    return resumen_conversacion(chatbot.cerrar(usuario, c))
