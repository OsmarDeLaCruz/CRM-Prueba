"""El motor: leer el outbox, crear los disparos y correr cada ejecución paso por paso.

No depende de Procrastinate. `procesar_eventos()` y `correr(ejecucion)` son funciones puras de Django que los trabajos
de `tareas.py` llaman; con AUTOMATIZACIONES_EN_LINEA (por defecto, si la base no es Postgres) `despachar` corre la
ejecución en el momento en vez de encolarla.

Cada paso de acción corre por `acciones.ejecutar` como la cuenta de la regla, por la vía «automatizacion» y con
`token_id` «automatizacion:<regla>:<ejecución>». Así cada Ejecucion (y cada Evento que deja) dice de qué disparo
salió, desde la misma transacción de la acción: de ahí salen la profundidad de cadena y el «no me disparo con lo mío».

Los demás disparadores viven aparte: programado y fecha relativa en `programados.py` (los corre `tick`), webhook
entrante en `vistas.py`. Todos crean su disparo con `crear_disparo_de`. Una ejecución `contaminada` (leyó texto de
terceros) corre sus pasos con `contexto.contaminar()`: cada Ejecucion de acción que deja lo anota.

Esperas y aprobaciones (`esperas.py`) detienen la ejecución con `reanudar_en`; `procesar_eventos` retoma las vencidas.
"""

import logging
from datetime import timedelta
from fnmatch import fnmatchcase

from django.db import IntegrityError, connection, transaction
from django.db.models import F, Q

from djangom import acciones, contexto
from djangom.acciones.ejecutor import confirmacion_que_ampara
from djangom.acciones.errores import ErrorDeAccion
from djangom.acciones.models import CuentaDeServicio, Ejecucion, Evento
from djangom.conf import ajuste

from . import avisos, esperas, ia, webhooks
from .condiciones import ErrorDeRegla, cumple, sustituir
from .models import Avance, EjecucionDeRegla, Estado, PasoEjecutado, Regla, TipoDisparador

log = logging.getLogger(__name__)

LECTOR = "eventos"
PREFIJO_TOKEN = "automatizacion:"
LOTE = 200
# Las que se disparan leyendo el outbox: el evento del CRM y el mensaje entrante a un bot (fase G), que es el evento
# `automatizaciones.mensaje_recibido` que publica chatbot.recibir.
DEL_OUTBOX = (TipoDisparador.EVENTO, TipoDisparador.MENSAJE)
EVENTO_MENSAJE = "automatizaciones.mensaje_recibido"
# Lo que publica djangom.bandeja por cada entrante de un canal, con bot o sin él.
EVENTOS_MENSAJE = (EVENTO_MENSAJE, "bandeja.mensaje_recibido")


def en_linea() -> bool:
    valor = ajuste("AUTOMATIZACIONES_EN_LINEA", None)
    return connection.vendor != "postgresql" if valor is None else bool(valor)


def profundidad_max() -> int:
    return int(ajuste("AUTOMATIZACIONES_PROFUNDIDAD_MAX", 5))


def token_de(ejecucion: EjecucionDeRegla) -> str:
    return f"{PREFIJO_TOKEN}{ejecucion.regla_id}:{ejecucion.pk}"


def origen_de(ejecucion_accion: Ejecucion | None) -> tuple[int, int] | None:
    """(regla, ejecución de regla) si la Ejecucion la corrió una automatización; None si fue una persona u otro
    agente. Solo cuenta la vía «automatizacion»: un token de MCP con ese texto no se hace pasar por una regla."""
    if ejecucion_accion is None or ejecucion_accion.via != "automatizacion":
        return None
    token = ejecucion_accion.token_id
    if not token.startswith(PREFIJO_TOKEN):
        return None
    try:
        regla, ejecucion = token.removeprefix(PREFIJO_TOKEN).split(":")
        return int(regla), int(ejecucion)
    except ValueError:
        return None


def variables_del_evento(evento: Evento) -> dict:
    datos = evento.datos if isinstance(evento.datos, dict) else {}
    modelo = None
    if evento.content_type_id:
        tipo = evento.content_type
        modelo = f"{tipo.app_label}.{tipo.model}"
    return {
        "id": evento.pk,
        "nombre": evento.nombre,
        "fecha": evento.fecha.isoformat(),
        "modelo": modelo,
        "object_id": evento.object_id,
        "accion": datos.get("accion"),
        "salida": datos.get("salida"),
        "datos": datos,
    }


def procesar_eventos(*, lote: int = LOTE) -> dict:
    """Lee el outbox desde la marca de avance, crea los disparos de las reglas activas y los despacha. Repasa además
    los eventos de los últimos AUTOMATIZACIONES_MARGEN_SEGUNDOS (60): en Postgres un id menor puede confirmarse
    después de uno mayor, y la marca lo saltaría. La unicidad (regla, clave) hace inofensivo el repaso.

    shortcut: una transacción que tarde más que el margen en confirmar deja su evento sin leer; subir el margen o
    pasar a un lector por LISTEN/NOTIFY si algún CRM lo necesita.

    En línea, los eventos que dejan las propias ejecuciones entran en el siguiente lote de la misma llamada.
    """
    for pk in recuperar_colgadas():
        despachar(EjecucionDeRegla.objects.get(pk=pk))
    esperas.reanudar_vencidas()
    avance, _ = Avance.objects.get_or_create(lector=LECTOR)
    reglas = list(Regla.objects.filter(activa=True, disparador_tipo__in=DEL_OUTBOX).select_related("cuenta"))
    resumen = {"eventos": 0, "disparos": 0}
    if not reglas:
        ultimo = Evento.objects.order_by("-pk").values_list("pk", flat=True).first() or 0
        _avanzar(avance, ultimo)
        return resumen
    margen = contexto.ahora() - timedelta(seconds=ajuste("AUTOMATIZACIONES_MARGEN_SEGUNDOS", 60))
    marca = avance.ultimo_evento
    # Por pk y con el índice dm_acciones_evento_fecha: el ordering por defecto (fecha, pk) ordenaba de más.
    repaso = list(
        Evento.objects.filter(pk__lte=marca, fecha__gte=margen)
        .order_by("pk")
        .select_related("ejecucion", "content_type")
    )
    _disparar(repaso, reglas, resumen)
    while True:
        eventos = list(
            Evento.objects.filter(pk__gt=marca).order_by("pk").select_related("ejecucion", "content_type")[:lote]
        )
        if not eventos:
            break
        _disparar(eventos, reglas, resumen)
        marca = eventos[-1].pk
        _avanzar(avance, marca)
    return resumen


def _avanzar(avance: Avance, hasta: int) -> None:
    Avance.objects.filter(pk=avance.pk, ultimo_evento__lt=hasta).update(ultimo_evento=hasta, fecha=contexto.ahora())


def _disparar(eventos, reglas, resumen) -> None:
    """Banco de carga 2026-10-31: el repaso del margen volvía a intentar cada (evento, regla) con un INSERT que fallaba
    por la unicidad (savepoint y rollback) y leía la profundidad del padre evento por evento. Ahora una consulta dice
    qué disparos ya existen y otra trae las profundidades de los padres; la unicidad sigue cuidando la carrera."""
    if not eventos:
        return
    claves = [f"evento:{e.pk}" for e in eventos]
    hechos = set(
        EjecucionDeRegla.objects.filter(regla__in=reglas, clave_disparo__in=claves).values_list(
            "regla_id", "clave_disparo"
        )
    )
    origenes = {e.pk: origen_de(e.ejecucion) for e in eventos}
    padres = dict(
        EjecucionDeRegla.objects.filter(pk__in={o[1] for o in origenes.values() if o}).values_list("pk", "profundidad")
    ) if any(origenes.values()) else {}  # fmt: skip
    for evento in eventos:
        resumen["eventos"] += 1
        origen = origenes[evento.pk]
        for regla in reglas:
            if (regla.pk, f"evento:{evento.pk}") in hechos or not _aplica(regla, evento, origen):
                continue
            ejecucion = crear_disparo(regla, evento, origen, padres=padres)
            if ejecucion is not None:
                resumen["disparos"] += 1
                despachar(ejecucion)


def _aplica(regla: Regla, evento: Evento, origen) -> bool:
    config = regla.disparador_config or {}
    if regla.disparador_tipo == TipoDisparador.MENSAJE:
        if evento.nombre not in EVENTOS_MENSAJE:
            return False
        salida = ((evento.datos or {}).get("salida") if isinstance(evento.datos, dict) else None) or {}
        if any(config.get(c) is not None and salida.get(c) != config[c] for c in ("bot", "bandeja", "canal")):
            return False
    elif not fnmatchcase(evento.nombre, config.get("evento", "")):
        return False
    if regla.activa_desde and evento.fecha < regla.activa_desde:
        return False
    if origen is not None and origen[0] == regla.pk and not regla.se_dispara_con_lo_propio:
        return False
    if config.get("filtro"):
        try:
            return cumple(config["filtro"], {"evento": variables_del_evento(evento)})
        except Exception as error:  # un evento venenoso no puede detener el lector de todas las reglas
            log.warning("Regla %s: el filtro no se pudo evaluar sobre el evento %s: %s", regla.pk, evento.pk, error)
            return False
    return True


def crear_disparo(regla: Regla, evento: Evento, origen=None, *, padres: dict | None = None) -> EjecucionDeRegla | None:
    """La EjecucionDeRegla de (regla, evento), o None si ya existía: el mismo evento no dispara dos veces.
    `padres` ({pk: profundidad}) evita la consulta del padre cuando el lote ya las trajo."""
    profundidad = 1
    if origen is not None:
        if padres is not None:
            padre = padres.get(origen[1])
        else:
            padre = EjecucionDeRegla.objects.filter(pk=origen[1]).values_list("profundidad", flat=True).first()
        # Sin la ejecución de origen (se borró) no se sabe la cadena: se toma como el tope, para que no siga sola.
        profundidad = (padre if padre is not None else profundidad_max()) + 1
    # Un mensaje entrante trae texto del cliente final: la ejecución corre contaminada, también si la regla lo agarró con
    # un patrón de evento («bandeja.*»). Igual el evento de una llamada que ya había leído texto de terceros.
    marcado = evento.contaminado or (isinstance(evento.datos, dict) and evento.datos.get("contaminado") is True)
    return crear_disparo_de(regla, f"evento:{evento.pk}", {"evento": variables_del_evento(evento)}, evento=evento,
                            profundidad=profundidad,
                            contaminada=marcado or regla.disparador_tipo == TipoDisparador.MENSAJE)  # fmt: skip


def crear_disparo_de(regla: Regla, clave: str, variables: dict, *, contaminada: bool = False, evento=None,
                     profundidad: int = 1) -> EjecucionDeRegla | None:  # fmt: skip
    """La EjecucionDeRegla de (regla, clave), o None si ya existía: la misma clave no dispara dos veces."""
    try:
        with transaction.atomic():
            return EjecucionDeRegla.objects.create(
                regla=regla, version_regla=regla.version, clave_disparo=clave, evento=evento, profundidad=profundidad,
                contaminada=contaminada, variables={**variables, "pasos": []},
            )  # fmt: skip
    except IntegrityError:
        return None


def tick() -> dict:
    """Todo lo periódico de una vez: el outbox, los programados y las fechas relativas."""
    resumen = procesar_eventos()
    from .programados import procesar_fechas, procesar_programadas

    resumen["programados"] = procesar_programadas()
    resumen["fechas"] = procesar_fechas()
    resumen["disparos"] += resumen["programados"] + resumen["fechas"]
    return resumen


def despachar(ejecucion: EjecucionDeRegla) -> None:
    if en_linea():
        correr(ejecucion)
    else:
        from .tareas import encolar

        transaction.on_commit(lambda: encolar(ejecucion.pk))


MOTIVO_REGLA_CAMBIO = (
    "La regla se editó mientras esta ejecución estaba a medias (versión {antes} → {ahora}): se detuvo "
    "para no correr pasos fuera de orden. Las ejecuciones nuevas usan la versión vigente."
)


def regla_cambio(ejecucion: EjecucionDeRegla) -> bool:
    """Una ejecución que ya avanzó con pasos de otra versión no sigue: retomaría por índice (`paso_actual`) sobre la
    lista nueva y caería en otro paso, con esperas de hasta 365 días de por medio. Un flujo de Python corre desde el
    inicio en cada intento, así que no le aplica."""
    return (
        ejecucion.paso_actual > 0 and not ejecucion.regla.flujo and ejecucion.version_regla != ejecucion.regla.version
    )


def correr(ejecucion: EjecucionDeRegla | int) -> EjecucionDeRegla:
    """Corre una ejecución pendiente desde su `paso_actual` hasta terminar. La toma con un update condicionado: dos
    trabajos con la misma ejecución no la corren dos veces. Devuelve la ejecución recargada."""
    pk = ejecucion if isinstance(ejecucion, int) else ejecucion.pk
    tomada = EjecucionDeRegla.objects.filter(pk=pk, estado=Estado.PENDIENTE).update(
        estado=Estado.CORRIENDO, intentos=F("intentos") + 1, iniciada=contexto.ahora()
    )
    ejecucion = EjecucionDeRegla.objects.select_related("regla", "regla__cuenta").get(pk=pk)
    if not tomada:
        return ejecucion
    try:
        with contexto.usar(via="automatizacion"):
            if ejecucion.contaminada:
                contexto.contaminar()
            _correr(ejecucion)
    except Exception as error:  # un bug no deja la ejecución «corriendo» para siempre
        log.exception("Ejecución de regla %s falló sin control", pk)
        _terminar(ejecucion, Estado.FALLIDA, f"{type(error).__name__}: {error}")
    return ejecucion


def _correr(ejecucion: EjecucionDeRegla) -> None:
    regla = ejecucion.regla
    if not regla.activa:
        return _terminar(ejecucion, Estado.CANCELADA, "La regla está pausada.")
    tope = profundidad_max()
    if ejecucion.profundidad > tope:
        return _terminar(
            ejecucion, Estado.FALLIDA,
            f"Cadena de automatizaciones: profundidad {ejecucion.profundidad} pasa el tope de {tope}.",
        )  # fmt: skip
    cuenta = regla.cuenta
    if cuenta is None or not CuentaDeServicio.objects.filter(usuario=cuenta).exists():
        return _terminar(ejecucion, Estado.FALLIDA, "La regla no tiene cuenta de servicio.")
    variables = ejecucion.variables or {}
    variables.setdefault("pasos", [])
    if ejecucion.paso_actual == 0:
        try:
            if not cumple(regla.condiciones, variables):
                return _terminar(ejecucion, Estado.HECHA, "No se cumplen las condiciones de la regla.")
        except ErrorDeRegla as error:
            return _terminar(ejecucion, Estado.FALLIDA, f"Condiciones de la regla: {error}")
    if regla_cambio(ejecucion):
        return _terminar(ejecucion, Estado.FALLIDA, MOTIVO_REGLA_CAMBIO.format(
            antes=ejecucion.version_regla, ahora=regla.version))  # fmt: skip
    if regla.flujo:  # fase F: la regla la representa una función de flujos.py
        from . import flujos

        resultado = flujos.correr(ejecucion, cuenta)
        return None if resultado is None else _terminar(ejecucion, *resultado)
    pasos = regla.pasos or []
    while ejecucion.paso_actual < len(pasos):
        orden = ejecucion.paso_actual
        paso = pasos[orden]
        tipo = paso.get("tipo")
        if tipo == "condicion":
            seguir = _paso_condicion(ejecucion, orden, paso, variables)
        elif tipo == "accion":
            seguir = _paso_accion(ejecucion, orden, paso, variables, cuenta)
        elif tipo == "webhook":
            seguir = _paso_webhook(ejecucion, orden, paso, variables)
        elif tipo == "notificar":
            seguir = _paso_notificar(ejecucion, orden, paso, variables)
        elif tipo == "esperar":
            seguir = esperas.paso_esperar(ejecucion, orden, paso, variables)
        elif tipo == "aprobacion":
            seguir = esperas.paso_aprobacion(ejecucion, orden, paso, variables)
        elif tipo == "ia":
            seguir = _paso_ia(ejecucion, orden, paso, variables)
        else:
            PasoEjecutado.objects.create(ejecucion=ejecucion, orden=orden, tipo=str(tipo), entrada=paso,
                                         error="Tipo de paso desconocido.")  # fmt: skip
            return _terminar(ejecucion, Estado.FALLIDA, f"Paso {orden + 1}: tipo desconocido {tipo!r}.")
        if seguir is not True:
            return None
        ejecucion.paso_actual = orden + 1
        ejecucion.variables = variables
        ejecucion.save(update_fields=["paso_actual", "variables"])
    _terminar(ejecucion, Estado.HECHA, "")


def _guardar_salida(variables: dict, orden: int, tipo: str, salida) -> None:
    pasos = variables["pasos"]
    while len(pasos) <= orden:
        pasos.append(None)
    pasos[orden] = {"tipo": tipo, "salida": salida}


def _paso_condicion(ejecucion, orden, paso, variables):
    grupo = {k: paso[k] for k in ("todas", "alguna") if k in paso}
    try:
        resultado = cumple(grupo, variables)
    except ErrorDeRegla as error:
        PasoEjecutado.objects.create(ejecucion=ejecucion, orden=orden, tipo="condicion", entrada=paso,
                                     error=str(error))  # fmt: skip
        return _terminar(ejecucion, Estado.FALLIDA, f"Paso {orden + 1}: {error}")
    PasoEjecutado.objects.create(ejecucion=ejecucion, orden=orden, tipo="condicion", entrada=paso,
                                 salida={"cumple": resultado})  # fmt: skip
    _guardar_salida(variables, orden, "condicion", {"cumple": resultado})
    if not resultado:
        ejecucion.variables = variables
        motivo = paso.get("motivo") or f"No se cumplió la condición del paso {orden + 1}."
        return _terminar(ejecucion, Estado.HECHA, motivo)
    return True


def confirmacion_aprobada(nombre: str, cuenta, token: str, datos) -> int | None:
    """La confirmación que una persona ya aprobó para este paso: al reintentar la ejecución, ampara la llamada. Sin esto
    cada reintento pediría otra y la aprobación nunca se usaría. Solo una vigente y de estos datos: sin ninguna, el ejecutor
    pide una nueva y la ejecución no se queda atascada en una que ya no sirve."""
    return confirmacion_que_ampara(nombre, cuenta, datos, via="automatizacion", token_id=token)


def _paso_accion(ejecucion, orden, paso, variables, cuenta):
    nombre = paso.get("accion", "")
    try:
        datos = sustituir(paso.get("datos") or {}, variables)
    except ErrorDeRegla as error:
        PasoEjecutado.objects.create(ejecucion=ejecucion, orden=orden, tipo="accion", entrada=paso, error=str(error))
        return _terminar(ejecucion, Estado.FALLIDA, f"Paso {orden + 1} ({nombre}): {error}")
    token = token_de(ejecucion)
    entrada = {"accion": nombre, "datos": datos}
    try:
        # La clave hace que reintentar no repita una acción que ya se hizo: devuelve el resultado guardado.
        hecho = acciones.ejecutar(nombre, cuenta, datos, via="automatizacion", token_id=token,
                                  clave_idempotencia=f"{token}:{orden}",
                                  confirmacion=confirmacion_aprobada(nombre, cuenta, token, datos))  # fmt: skip
    except ErrorDeAccion as error:
        bitacora = Ejecucion.objects.filter(token_id=token, accion=nombre[:80]).order_by("-pk").first()
        salida = {"resultado": error.resultado, "errores": error.errores}
        PasoEjecutado.objects.create(ejecucion=ejecucion, orden=orden, tipo="accion", entrada=entrada, salida=salida,
                                     error=error.mensaje, accion_ejecucion=bitacora)  # fmt: skip
        return _terminar(ejecucion, Estado.FALLIDA, f"Paso {orden + 1} ({nombre}) {error.resultado}: {error.mensaje}")
    PasoEjecutado.objects.create(ejecucion=ejecucion, orden=orden, tipo="accion", entrada=entrada, salida=hecho.salida,
                                 accion_ejecucion_id=hecho.ejecucion)  # fmt: skip
    _guardar_salida(variables, orden, "accion", hecho.salida)
    return True


def _paso_webhook(ejecucion, orden, paso, variables):
    """Externo: lo que responde el otro sistema es texto de terceros y contamina los pasos que siguen."""
    try:
        cuerpo = sustituir(paso.get("cuerpo") or {}, variables)
    except ErrorDeRegla as error:
        PasoEjecutado.objects.create(ejecucion=ejecucion, orden=orden, tipo="webhook", entrada=paso, error=str(error))
        return _terminar(ejecucion, Estado.FALLIDA, f"Paso {orden + 1} (webhook): {error}")
    entrada = {"url": paso.get("url", ""), "cuerpo": cuerpo}
    secreto = ejecucion.regla.saliente_secreto
    try:
        if not secreto:
            raise webhooks.WebhookRechazado(
                "La regla no tiene secreto saliente: rótalo con automatizaciones.rotar_webhook."
            )
        salida = webhooks.mandar(entrada["url"], cuerpo, secreto, f"{ejecucion.pk}:{orden}")
    except webhooks.WebhookRechazado as error:
        PasoEjecutado.objects.create(ejecucion=ejecucion, orden=orden, tipo="webhook", entrada=entrada,
                                     error=str(error))  # fmt: skip
        return _terminar(ejecucion, Estado.FALLIDA, f"Paso {orden + 1} (webhook): {error}")
    except RuntimeError as error:
        motivo, salida = error.args[0], (error.args[1] if len(error.args) > 1 else None)
        _contaminar(ejecucion)
        PasoEjecutado.objects.create(ejecucion=ejecucion, orden=orden, tipo="webhook", entrada=entrada, salida=salida,
                                     error=motivo)  # fmt: skip
        return _terminar(ejecucion, Estado.FALLIDA, f"Paso {orden + 1} (webhook): {motivo}")
    _contaminar(ejecucion)
    PasoEjecutado.objects.create(ejecucion=ejecucion, orden=orden, tipo="webhook", entrada=entrada, salida=salida)
    _guardar_salida(variables, orden, "webhook", salida)
    return True


def _contaminar(ejecucion: EjecucionDeRegla) -> None:
    contexto.contaminar()
    if not ejecucion.contaminada:
        ejecucion.contaminada = True
        ejecucion.save(update_fields=["contaminada"])


def _paso_notificar(ejecucion, orden, paso, variables):
    try:
        salida = avisos.notificar(ejecucion, paso, variables)
    except ErrorDeRegla as error:
        PasoEjecutado.objects.create(ejecucion=ejecucion, orden=orden, tipo="notificar", entrada=paso, error=str(error))
        return _terminar(ejecucion, Estado.FALLIDA, f"Paso {orden + 1} (notificar): {error}")
    PasoEjecutado.objects.create(ejecucion=ejecucion, orden=orden, tipo="notificar", entrada=paso, salida=salida)
    _guardar_salida(variables, orden, "notificar", salida)
    return True


def _paso_ia(ejecucion, orden, paso, variables):
    """Lo que responde la IA es texto contaminado, aunque la respuesta no sirva: ya se leyó."""
    try:
        entrada, valor, consumo = ia.correr(ejecucion, paso, variables)
    except ia.ErrorDeIA as error:
        if error.consumo is not None:
            _contaminar(ejecucion)
        PasoEjecutado.objects.create(ejecucion=ejecucion, orden=orden, tipo="ia", entrada=error.entrada or paso,
                                     salida=error.consumo and {"consumo": error.consumo}, error=str(error))  # fmt: skip
        return _terminar(ejecucion, Estado.FALLIDA, f"Paso {orden + 1} (ia): {error}")
    _contaminar(ejecucion)
    PasoEjecutado.objects.create(ejecucion=ejecucion, orden=orden, tipo="ia", entrada=entrada,
                                 salida={"valor": valor, "consumo": consumo})  # fmt: skip
    variables.setdefault("ia", {})[paso["variable"]] = valor
    _guardar_salida(variables, orden, "ia", valor)
    return True


def _terminar(ejecucion: EjecucionDeRegla, estado: str, motivo: str) -> None:
    ejecucion.estado = estado
    ejecucion.error = motivo[:4000]
    ejecucion.terminada = contexto.ahora()
    ejecucion.save(update_fields=["estado", "error", "terminada", "variables", "paso_actual"])
    return None


def recuperar_colgadas() -> list[int]:
    """Una «corriendo» que pasa de AUTOMATIZACIONES_CORRIENDO_MINUTOS (30) es de un worker que murió a la mitad:
    vuelve a pendiente desde su `paso_actual`. Repetir es seguro: cada acción lleva su clave de idempotencia, la que
    ya se confirmó devuelve su resultado guardado y la reserva de una que murió vence antes (ACCIONES_RESERVA_MINUTOS)."""
    hace = contexto.ahora() - timedelta(minutes=ajuste("AUTOMATIZACIONES_CORRIENDO_MINUTOS", 30))
    colgadas = list(
        EjecucionDeRegla.objects.filter(estado=Estado.CORRIENDO, iniciada__lt=hace).values_list("pk", flat=True)[:200]
    )
    if colgadas:
        EjecucionDeRegla.objects.filter(pk__in=colgadas, estado=Estado.CORRIENDO).update(estado=Estado.PENDIENTE)
        log.warning("Ejecuciones colgadas vueltas a pendiente: %s", colgadas)
    return colgadas


def pendientes_vencidas() -> Q:
    """Las que un worker perdió («pendiente» sin trabajo): lo que vuelve a encolar el barrido periódico."""
    hace = contexto.ahora() - timedelta(minutes=ajuste("AUTOMATIZACIONES_PENDIENTE_MINUTOS", 10))
    return Q(estado=Estado.PENDIENTE, creada__lt=hace)
