"""Une la bandeja con el chatbot de djangom.automatizaciones, que es opcional: aquí y solo aquí se importa.

Ida: cada entrante de una conversación con el bot entra por `chatbot.responder` a su conversación de bot (origen
«bandeja», `referencia` = pk de la conversación de bandeja). Vuelta: `chatbot.registrar_gancho` llama a
`al_decir_el_chatbot` con cada mensaje que el chatbot publica: lo que dice el bot o una persona desde su consola sale por
el canal, lo de sistema queda como mensaje de sistema, y el estado de allá se copia acá (traspaso, cierre, devolución).
Lo que nace en la bandeja le avisa al chatbot con `al_canal=False`: si no, volvería de rebote.

Alcance (0.12.2, auditoría de seguridad run-1): `alcance_de_bot` se registra para la conversación de bot. La de origen
«bandeja» la ve quien ve su conversación de bandeja (agente de esa bandeja o quien administra el módulo bandeja); las
de consola, como antes. Antes bastaba automatizaciones.editar para leerla, tomarla y contestarle al cliente.
"""

import logging

from django.apps import apps
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from djangom.candados import bloquear

from . import canales
from .models import Cambio, Conversacion, Direccion, EstadoConversacion, EstadoEntrega, Mensaje, TipoMensaje, base

log = logging.getLogger(__name__)

ORIGEN = "bandeja"


def instalado() -> bool:
    return apps.is_installed("djangom.automatizaciones")


def bot_activo(bot_id: int) -> bool:
    if not instalado():
        return False
    from djangom.automatizaciones.models import Bot

    return Bot.objects.filter(pk=bot_id, activo=True).exists()


def validar_bot(bot_id: int) -> None:
    if not instalado():
        raise ValidationError({"bot_id": "Este CRM no tiene djangom.automatizaciones."})
    from djangom.automatizaciones.models import Bot

    if not Bot.objects.filter(pk=bot_id).exists():
        raise ValidationError({"bot_id": "Ese bot no existe."})


def alcance_de_bot(usuario, qs):
    """Las conversaciones de bot que no vienen de la bandeja, más las de bandeja cuya conversación ve `usuario`.
    Quien no ve ninguna bandeja recibe las primeras con una consulta igual para todos: así `revisar_autoridad` compara
    con certeza a quien arma un bot o una regla y a su cuenta de servicio cuando ninguno de los dos ve una bandeja."""
    from django.db.models import CharField, Q
    from django.db.models.functions import Cast

    from djangom import permisos

    from .apps import MODULO
    from .models import Bandeja

    # Quien administra la bandeja ve todas sus conversaciones: su alcance es el modelo entero, sin filtro que comparar.
    if permisos.puede(usuario, f"{MODULO}.administrar"):
        return qs
    if not permisos.visibles(usuario, Bandeja).exists():
        return qs.exclude(origen=ORIGEN)
    vistas = permisos.visibles(usuario, Conversacion).annotate(ref=Cast("pk", CharField())).values("ref")
    return qs.filter(~Q(origen=ORIGEN) | Q(referencia__in=vistas))


def _de_bandeja(conversacion: Conversacion, *, crear: bool = False):
    """La conversación de bot vigente. La cerrada queda atrás con su memoria: lo que se reabre empieza otra."""
    if not instalado():
        return None
    from djangom.automatizaciones import chatbot
    from djangom.automatizaciones.models import Bot
    from djangom.automatizaciones.models import Conversacion as DeBot
    from djangom.automatizaciones.models import EstadoConversacion as EstadoBot

    vigente = (
        DeBot.objects.filter(origen=ORIGEN, referencia=str(conversacion.pk)).exclude(estado=EstadoBot.CERRADA)
        .order_by("-pk").first()
    )  # fmt: skip
    if vigente is not None or not crear:
        return vigente
    bot = Bot.objects.get(pk=conversacion.bandeja.bot_id)
    return chatbot.abrir(bot, origen=ORIGEN, referencia=str(conversacion.pk), titulo=str(conversacion.identidad))


def entregar(conversacion: Conversacion, mensaje: Mensaje) -> None:
    """Dentro de la transacción del entrante; el bot contesta al confirmar. Si la atiende una persona el bot calla, pero el
    mensaje entra igual a su memoria, para cuando vuelva. Sin publicar: la bandeja ya publicó
    `bandeja.mensaje_recibido`, y dos eventos dispararían dos veces una misma regla."""
    de_bot = _de_bandeja(conversacion, crear=conversacion.con_bot)
    if de_bot is None:
        return
    from djangom.automatizaciones import chatbot

    texto = mensaje.cuerpo.strip() or f"[{mensaje.get_tipo_display()} sin texto]"
    chatbot.responder(de_bot, texto, publicar=False)


def al_tomar(usuario, conversacion: Conversacion) -> None:
    de_bot = _de_bandeja(conversacion)
    if de_bot is None:
        return
    from djangom.automatizaciones import chatbot
    from djangom.automatizaciones.models import EstadoConversacion as EstadoBot

    if de_bot.estado == EstadoBot.BOT or de_bot.asignada_a_id != usuario.pk:
        chatbot.tomar(usuario, de_bot, al_canal=False)


def al_responder(usuario, conversacion: Conversacion, texto: str) -> None:
    """Lo que dice la persona entra a la memoria del bot, para cuando vuelva."""
    de_bot = _de_bandeja(conversacion)
    if de_bot is None:
        return
    from djangom.automatizaciones import chatbot

    al_tomar(usuario, conversacion)
    de_bot.refresh_from_db()
    chatbot.responder_como_humano(usuario, de_bot, texto, al_canal=False)


def al_devolver(usuario, conversacion: Conversacion) -> None:
    from djangom.automatizaciones import chatbot
    from djangom.automatizaciones.models import EstadoConversacion as EstadoBot

    de_bot = _de_bandeja(conversacion, crear=True)
    if de_bot.estado == EstadoBot.HUMANO:
        chatbot.devolver(usuario, de_bot, al_canal=False)


def al_resolver(usuario, conversacion: Conversacion) -> None:
    de_bot = _de_bandeja(conversacion)
    if de_bot is None:
        return
    from djangom.automatizaciones import chatbot

    chatbot.cerrar(usuario, de_bot, al_canal=False)


def al_decir_el_chatbot(de_bot_mensaje) -> None:
    """Gancho de salida del chatbot, ya confirmada su transacción. Un canal que no admite el envío deja el mensaje en
    fallido y a la vista: el bot ya dio la respuesta por dicha."""
    from djangom.automatizaciones.models import EstadoConversacion as EstadoBot
    from djangom.automatizaciones.models import RolMensaje

    de_bot = de_bot_mensaje.conversacion
    with transaction.atomic(using=base()):
        conversacion = (
            bloquear(Conversacion.objects.all()).select_related("bandeja").filter(pk=de_bot.referencia or None).first()
        )
        if conversacion is None:
            log.warning("La conversación de bot %s apunta a una de bandeja que no existe", de_bot.pk)
            return
        cambios = {"con_bot": de_bot.estado == EstadoBot.BOT}
        if de_bot.estado == EstadoBot.HUMANO and de_bot.asignada_a_id:
            cambios["asignado_a_id"] = de_bot.asignada_a_id
        if de_bot.estado == EstadoBot.CERRADA:
            cambios["estado"] = EstadoConversacion.RESUELTA
        for campo, valor in cambios.items():
            setattr(conversacion, campo, valor)
        conversacion.ultima_actividad_en = timezone.now()
        conversacion.save(update_fields=[*cambios, "ultima_actividad_en"])
        rol = de_bot_mensaje.rol
        if rol == RolMensaje.SISTEMA:
            Mensaje.objects.create(
                bandeja_id=conversacion.bandeja_id, conversacion=conversacion, direccion=Direccion.SISTEMA,
                cuerpo=de_bot_mensaje.texto, contaminado=True,
            )  # fmt: skip
            Cambio.anotar(conversacion, "mensaje")
        elif rol in (RolMensaje.BOT, RolMensaje.HUMANO):
            _salir(conversacion, de_bot_mensaje.texto, usuario=de_bot_mensaje.autor, por_bot=rol == RolMensaje.BOT)


def _salir(conversacion: Conversacion, texto: str, *, usuario, por_bot: bool) -> None:
    from . import salida, servicios

    try:
        servicios.revisar_envio(conversacion, texto, por_bot=por_bot)
    except (ValidationError, canales.CanalDesconocido) as error:
        mensajes = error.messages if isinstance(error, ValidationError) else [str(error)]
        Mensaje.objects.create(
            bandeja_id=conversacion.bandeja_id, conversacion=conversacion, direccion=Direccion.SALIENTE,
            tipo=TipoMensaje.TEXTO, cuerpo=texto, estado=EstadoEntrega.FALLIDO, error="; ".join(mensajes),
            enviado_por=usuario, por_bot=por_bot, contaminado=True,
        )  # fmt: skip
        Cambio.anotar(conversacion, "mensaje")
        return
    salida.crear_saliente(conversacion, cuerpo=texto, usuario=usuario, por_bot=por_bot, contaminado=True)
