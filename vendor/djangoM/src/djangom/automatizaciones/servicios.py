"""Escrituras sobre reglas: crear, editar, activar, pausar, reintentar y rotar los secretos de webhook, y marcar avisos
como leídos. Las llaman las acciones de `acciones.py`; la forma del JSON ya viene validada por `esquema.py`, aquí se
revisa lo que pide la base, el catálogo y la seguridad.

Secretos de webhook: se generan al crear o editar la regla cuando su disparador es webhook (token de la URL y secreto
de la firma) o cuando un paso es webhook (secreto saliente), y al rotarlos. Se muestran una sola vez: van en el
atributo `secretos` de la Regla que devuelve el servicio (en `Hecho.valor`), nunca en la salida JSON de la acción,
que guardan la bitácora y el outbox."""

from datetime import timedelta
from fnmatch import fnmatchcase

from django.apps import apps
from django.contrib.auth import get_user_model
from django.core.exceptions import EmptyResultSet, ValidationError
from django.db import transaction

from djangom import contexto, permisos
from djangom.acciones import registro
from djangom.acciones.errores import FueraDeAlcance, NoEncontrado
from djangom.acciones.models import CuentaDeServicio
from djangom.permisos import NIVELES
from djangom.permisos.nucleo import _restringido as restringido
from djangom.permisos.nucleo import partir

from . import esperas, esquema, programados, webhooks
from .models import Aprobacion, Aviso, Bot, EjecucionDeRegla, Estado, EstadoAprobacion, Regla, TipoDisparador

# Una aprobación es decisión de una persona: ninguna regla la toma por ella.
DECISIONES = ("automatizaciones.aprobar", "automatizaciones.rechazar")


def revisar_autoridad(usuario, regla: Regla, *, abre=()) -> list[str]:
    """Lo que la regla podría hacer y quien la arma no; vacío si puede. Es el único punto que lo decide: lo llaman
    crear, editar y activar (por `_validar`) y rotar el webhook, por acción o por pantalla. Sin esto, quien administra
    automatizaciones haría correr cualquier cosa como una cuenta con un rol más amplio que el suyo. Una persona
    administradora pasa siempre.

    - La cuenta de servicio no puede tener en ningún módulo más nivel que esa persona, ni ser administradora.
    - Los pasos de acción piden el permiso de la acción, y ninguna es solo de personas.
    - El disparador pide `ver` del módulo que lee: el del modelo por fecha; por evento, el del prefijo del patrón
      (`fichas.*` → fichas) y el de cada acción del catálogo cuyo evento empata. Un patrón sin módulo concreto
      (comodín en el prefijo, como `*`, o un prefijo que no es módulo ni evento de ninguna acción) solo lo arma una
      persona administradora: no se sabe qué datos le llegarían. El evento de un flujo no se revisa: lo fija el
      código del proyecto, no quien edita la regla (y sus pasos y su cuenta tampoco se editan: `editar`).
    - Por mensaje, `ver` del módulo de cada evento de mensaje y, con la bandeja instalada, ver la bandeja elegida o,
      sin ella, todas: la regla recibe el texto de cada entrante, y el evento no pasa por el alcance de la cuenta.
    - Alcance por fila: la regla lee con el de la cuenta, no con el de quien la arma. En cada modelo con alcance por
      fila de los módulos que toca (los de sus pasos y su disparador, los modelos que esos módulos declaran, el modelo
      de cada acción y el de la fecha), la cuenta no puede ver más que esa persona. Como el alcance es una función
      del proyecto, solo se acepta lo que se compara con certeza: que esa persona vea el modelo entero, que la cuenta
      no vea nada, o que las dos consultas salgan idénticas (mismo SQL, mismos parámetros). Lo demás se niega, también
      «solo lo mío» con dos usuarios distintos: la cuenta vería lo suyo, que esa persona no ve.

    `abre`: definiciones de acción que corren como la cuenta sin ser pasos (las que deja el alcance de un bot); su
    módulo y su modelo entran a la revisión de alcance por fila."""
    if usuario is None or permisos.es_admin(usuario):
        return []
    faltas = []
    cuenta = get_user_model().objects.filter(pk=regla.cuenta_id).first() if regla.cuenta_id is not None else None
    if cuenta is not None and permisos.es_admin(cuenta):
        faltas.append("La cuenta de servicio es administradora: solo una persona administradora la asigna.")
    elif cuenta is not None:
        for modulo in permisos.registro.modulos:
            de_cuenta, propio = permisos.nivel_de(cuenta, modulo), permisos.nivel_de(usuario, modulo)
            if NIVELES.index(de_cuenta) > NIVELES.index(propio):
                faltas.append(f"La cuenta de servicio tiene «{de_cuenta}» en {modulo} y tú «{propio}».")
    modulos, modelos = set(), set()
    if regla.disparador_tipo == TipoDisparador.FECHA:
        etiqueta = str((regla.disparador_config or {}).get("modelo", ""))
        modulo = programados.modulo_de(etiqueta)
        if modulo and not permisos.puede(usuario, f"{modulo}.ver"):
            faltas.append(f"Tu rol no ve {modulo}: no puedes armar una regla sobre las fechas de {etiqueta}.")
        modulos.add(modulo)
        modelos.add(_modelo(etiqueta))
    if regla.disparador_tipo == TipoDisparador.EVENTO and not regla.flujo:  # el de un flujo lo fija el código
        faltas += _faltas_de_evento(usuario, str((regla.disparador_config or {}).get("evento", "")), modulos)
    if regla.disparador_tipo == TipoDisparador.MENSAJE:
        faltas += _faltas_de_mensaje(usuario, regla.disparador_config or {})
    for definicion in abre:
        if not definicion.cuenta_propia:
            modulos.add(partir(definicion.permiso_base)[0])
        modelos.add(definicion.modelo)
    acciones = registro.todas_por_nombre()
    for orden, paso in enumerate(regla.pasos or []):
        definicion = acciones.get(paso.get("accion")) if paso.get("tipo") == "accion" else None
        if definicion is None:
            continue
        if definicion.solo_personas:
            faltas.append(f"Paso {orden + 1}: {definicion.nombre} solo la hace una persona, no una regla.")
        elif not definicion.permite(usuario):
            faltas.append(f"Paso {orden + 1}: tu rol no permite {definicion.nombre}.")
        if not definicion.cuenta_propia:
            modulos.add(partir(definicion.permiso_base)[0])
        modelos.add(definicion.modelo)
    if cuenta is not None and not faltas:
        faltas += _faltas_de_alcance(usuario, cuenta, modulos, modelos)
    return faltas


def _faltas_de_evento(usuario, patron: str, modulos: set) -> list[str]:
    """`ver` de cada módulo cuyo evento puede empatar `patron`; los agrega a `modulos` para el alcance por fila."""
    prefijo = patron.split(".", 1)[0]
    if not prefijo or any(c in prefijo for c in "*?["):
        return [f"El evento «{patron}» no es de un módulo concreto: solo una persona administradora lo usa."]
    de_evento = {partir(d.permiso_base)[0] for d in registro.todas_por_nombre().values()
                 if d.evento and not d.cuenta_propia and fnmatchcase(d.evento, patron)}  # fmt: skip
    if prefijo in permisos.registro.modulos:
        de_evento.add(prefijo)
    if not de_evento:
        return [f"El evento «{patron}» no es de ningún módulo: solo una persona administradora lo usa."]
    modulos |= de_evento
    return [f"Tu rol no ve {m}: no puedes armar una regla sobre sus eventos." for m in sorted(de_evento)
            if not permisos.puede(usuario, f"{m}.ver")]  # fmt: skip


def _faltas_de_mensaje(usuario, config: dict) -> list[str]:
    from .motor import EVENTOS_MENSAJE

    faltas = [f"Tu rol no ve {m}: no puedes armar una regla sobre sus mensajes."
              for m in sorted({e.split(".", 1)[0] for e in EVENTOS_MENSAJE})
              if m in permisos.registro.modulos and not permisos.puede(usuario, f"{m}.ver")]  # fmt: skip
    bandeja = _modelo("djangom_bandeja.Bandeja")
    if faltas or bandeja is None or not restringido(bandeja):
        return faltas
    vistas = permisos.visibles(usuario, bandeja)
    if config.get("bandeja") is None:
        if _consulta(vistas) != _consulta(bandeja._default_manager.all()):
            faltas.append(
                "Sin bandeja elegida la regla recibe los mensajes de todas y tú no ves todas: elige una tuya."
            )
    elif not vistas.filter(pk=config["bandeja"]).exists():
        faltas.append("No ves esa bandeja: la regla recibiría sus mensajes.")
    return faltas


def _modelo(etiqueta: str):
    try:
        return apps.get_model(etiqueta)
    except (LookupError, ValueError):
        return None


def _consulta(qs):
    """(SQL, parámetros) de `qs`; None si no puede traer nada."""
    try:
        return qs.query.sql_with_params()
    except EmptyResultSet:
        return None


def _faltas_de_alcance(usuario, cuenta, modulos: set, modelos: set) -> list[str]:
    modelos = set(modelos) | {_modelo(e) for e, m in permisos.registro.modelos.items() if m in modulos}
    faltas = []
    for modelo in sorted((m for m in modelos if m is not None), key=lambda m: m._meta.label_lower):
        if not restringido(modelo):
            continue
        propia = _consulta(permisos.visibles(usuario, modelo))
        if propia == _consulta(modelo._default_manager.all()):
            continue
        de_cuenta = _consulta(permisos.visibles(cuenta, modelo))
        if de_cuenta is None or de_cuenta == propia:
            continue
        faltas.append(f"La cuenta de servicio no tiene tu alcance por fila en {modelo._meta.verbose_name_plural}: "
                      "podría leer registros que tú no ves. Solo una persona administradora arma esta regla.")  # fmt: skip
    return faltas


def _validar(regla: Regla, usuario=None) -> None:
    errores: dict[str, list[str]] = {}
    faltas = revisar_autoridad(usuario, regla)
    if faltas:
        errores["cuenta_id"] = faltas
    for orden, paso in enumerate(regla.pasos or []):
        if paso.get("tipo") == "accion" and paso.get("accion") not in registro.todas_por_nombre():
            errores.setdefault("pasos", []).append(f"Paso {orden + 1}: no existe la acción {paso.get('accion')!r}.")
        if paso.get("tipo") == "webhook":
            for problema in webhooks.problemas_de_url(paso.get("url", "")):
                errores.setdefault("pasos", []).append(f"Paso {orden + 1}: {problema}")
        if paso.get("tipo") == "notificar" and paso.get("rol") and paso["rol"] not in permisos.registro.roles:
            errores.setdefault("pasos", []).append(f"Paso {orden + 1}: no existe el rol {paso['rol']!r}.")
        for problema in _problemas_de_espera(paso):
            errores.setdefault("pasos", []).append(f"Paso {orden + 1}: {problema}")
    if regla.disparador_tipo == TipoDisparador.FECHA:
        for problema in programados.problemas_de_fecha(regla.disparador_config or {}):
            errores.setdefault("disparador", []).append(problema)
    bot = (regla.disparador_config or {}).get("bot") if regla.disparador_tipo == TipoDisparador.MENSAJE else None
    if bot is not None and not Bot.objects.filter(pk=bot).exists():
        errores.setdefault("disparador", []).append(f"No existe el bot {bot}.")
    if regla.cuenta_id is not None and not CuentaDeServicio.objects.filter(usuario_id=regla.cuenta_id).exists():
        errores.setdefault("cuenta_id", []).append("La regla corre como una cuenta de servicio, no como una persona.")
    if regla.activa and regla.cuenta_id is None:
        errores.setdefault("cuenta_id", []).append("Sin cuenta de servicio la regla no se puede activar.")
    if errores:
        raise ValidationError(errores)


def _problemas_de_espera(paso: dict) -> list[str]:
    """Esperar y aprobación (fase C): el tope de AUTOMATIZACIONES_ESPERA_MAX_DIAS, el rol, que ningún aprobador sea
    cuenta de servicio y que ningún paso de acción decida una aprobación."""
    tope = esperas.espera_max_dias()
    tipo = paso.get("tipo")
    problemas = []
    if tipo == "accion" and paso.get("accion") in DECISIONES:
        problemas.append(f"una automatización no puede usar {paso['accion']}: aprobar es decisión de una persona.")
    if tipo == "esperar":
        d = paso.get("duracion") or {}
        if d and (d.get("dias", 0) * 1440 + d.get("horas", 0) * 60 + d.get("minutos", 0)) > tope * 1440:
            problemas.append(f"la espera pasa el tope de {tope} días.")
        hasta = esquema.fecha_iso(paso.get("hasta"))
        if hasta is not None and hasta - contexto.ahora() > timedelta(days=tope):
            problemas.append(f"la espera pasa el tope de {tope} días.")
    if tipo == "aprobacion":
        if paso.get("caduca_horas", 72) > tope * 24:
            problemas.append(f"`caduca_horas` pasa el tope de {tope} días.")
        if paso.get("rol") and paso["rol"] not in permisos.registro.roles:
            problemas.append(f"no existe el rol {paso['rol']!r}.")
        if CuentaDeServicio.objects.filter(usuario_id__in=paso.get("usuarios") or []).exists():
            problemas.append("una cuenta de servicio no puede aprobar: los aprobadores son personas.")
    return problemas


def crear(usuario, *, nombre, disparador_tipo, disparador_config, condiciones, pasos, cuenta_id, activa=False,
          se_dispara_con_lo_propio=False) -> Regla:  # fmt: skip
    regla = Regla(
        nombre=nombre, disparador_tipo=disparador_tipo, disparador_config=disparador_config, condiciones=condiciones,
        pasos=pasos, cuenta_id=cuenta_id, activa=activa, activa_desde=contexto.ahora() if activa else None,
        se_dispara_con_lo_propio=se_dispara_con_lo_propio, creada_por=usuario,
    )  # fmt: skip
    _validar(regla, usuario)
    regla.secretos = _secretos_que_faltan(regla)
    regla.save()
    return regla


def _secretos_que_faltan(regla: Regla) -> dict:
    """Genera lo que la regla necesita y no tiene; devuelve lo generado, para mostrarlo una vez."""
    nuevos = {}
    if regla.disparador_tipo == TipoDisparador.WEBHOOK and not regla.webhook_token_hash:
        nuevos.update(_rotar_entrante(regla))
    if any(p.get("tipo") == "webhook" for p in regla.pasos or []) and not regla.saliente_secreto:
        nuevos.update(_rotar_saliente(regla))
    return nuevos


def _rotar_entrante(regla: Regla) -> dict:
    token, secreto = webhooks.nuevo_secreto(), webhooks.nuevo_secreto()
    regla.webhook_token_hash, regla.webhook_secreto = webhooks.hash_token(token), secreto
    return {"webhook_token": token, "webhook_secreto": secreto}


def _rotar_saliente(regla: Regla) -> dict:
    regla.saliente_secreto = webhooks.nuevo_secreto()
    return {"saliente_secreto": regla.saliente_secreto}


def rotar_webhook(regla: Regla, que: str = "entrante", usuario=None) -> Regla:
    """Un token y un secreto nuevos para el webhook entrante («entrante») o un secreto saliente nuevo («saliente»);
    lo anterior deja de servir en el acto. Lo nuevo va en `regla.secretos`, una sola vez.

    Con el token y el secreto se dispara la regla como su cuenta de servicio: rotarlos pide la misma autoridad que
    armarla (`revisar_autoridad`)."""
    faltas = revisar_autoridad(usuario, regla)
    if faltas:
        raise ValidationError({"cuenta_id": faltas})
    if que == "entrante":
        if regla.disparador_tipo != TipoDisparador.WEBHOOK:
            raise ValidationError("La regla no se dispara por webhook.")
        regla.secretos = _rotar_entrante(regla)
        regla.save(update_fields=["webhook_token_hash", "webhook_secreto"])
    else:
        regla.secretos = _rotar_saliente(regla)
        regla.save(update_fields=["saliente_secreto"])
    return regla


def marcar_leidos(usuario, ids: list[int] | None = None, todos: bool = False) -> int:
    """Marca como leídos los avisos del propio usuario: un id ajeno se ignora, no se confirma que exista."""
    qs = Aviso.objects.filter(usuario=usuario, leido=False)
    if not todos:
        qs = qs.filter(pk__in=ids or [])
    return qs.update(leido=True)


def editar(regla: Regla, cambios: dict, usuario=None) -> Regla:
    """Solo los campos que vienen. Cada edición sube la versión; las ejecuciones guardan con cuál corrieron."""
    del_codigo = {"disparador_tipo", "disparador_config", "condiciones", "pasos", "cuenta_id",
                  "se_dispara_con_lo_propio"}  # fmt: skip
    if regla.flujo and del_codigo & set(cambios):
        raise ValidationError(f"La regla es el flujo {regla.flujo!r}: su disparador, condiciones y cuenta se cambian "
                              "en el código y se aplican con `automatizaciones sincronizar_flujos`.")  # fmt: skip
    for campo, valor in cambios.items():
        setattr(regla, campo, valor)
    _validar(regla, usuario)
    if "disparador_tipo" in cambios and regla.disparador_tipo != TipoDisparador.WEBHOOK:
        regla.webhook_token_hash = regla.webhook_secreto = ""  # dejar de ser webhook apaga su URL
    regla.secretos = _secretos_que_faltan(regla)
    regla.version += 1
    regla.modificada = contexto.ahora()
    regla.save()
    return regla


def activar(regla: Regla, usuario=None) -> Regla:
    if regla.activa:
        return regla
    regla.activa = True
    _validar(regla, usuario)
    regla.activa_desde = contexto.ahora()
    regla.save(update_fields=["activa", "activa_desde"])
    return regla


def pausar(regla: Regla) -> Regla:
    if regla.activa:
        regla.activa = False
        regla.save(update_fields=["activa"])
    return regla


def reintentar(ejecucion: EjecucionDeRegla) -> EjecucionDeRegla:
    """Una fallida vuelve a pendiente desde el paso que falló; los pasos hechos no se repiten (sus acciones llevan
    clave de idempotencia). Se despacha al confirmar la transacción."""
    from . import motor

    if ejecucion.estado != Estado.FALLIDA:
        raise ValidationError(f"Solo se reintenta una ejecución fallida; esta está «{ejecucion.get_estado_display()}».")
    if motor.regla_cambio(ejecucion):
        raise ValidationError(
            "La regla se editó después de esta ejecución: reintentarla correría pasos fuera de orden."
        )
    ejecucion.estado = Estado.PENDIENTE
    ejecucion.error = ""
    ejecucion.terminada = None
    ejecucion.save(update_fields=["estado", "error", "terminada"])
    transaction.on_commit(lambda: motor.despachar(ejecucion))
    return ejecucion


def _decidir(usuario, aprobacion_id: int, estado: str, motivo: str) -> Aprobacion:
    """Solo una persona aprobadora, por la pantalla del CRM: cualquier vía de agente (MCP, CLI, asistente, otra
    automatización) responde FueraDeAlcance aunque el usuario sea aprobador. Un id ajeno responde «no encontrado», sin
    confirmar que existe. La decisión se toma con un update condicionado: de dos a la vez, gana una."""
    from . import motor

    if contexto.actual().es_agente or CuentaDeServicio.objects.filter(usuario=usuario).exists():
        raise FueraDeAlcance(
            "Una aprobación la decide una persona en el CRM: ningún agente, integración ni automatización puede "
            "aprobar o rechazar."
        )
    aprobacion = Aprobacion.objects.filter(pk=aprobacion_id, aprobadores=usuario).first()
    if aprobacion is None:
        raise NoEncontrado(f"No se encontró la aprobación {aprobacion_id}.")
    ahora = contexto.ahora()
    with transaction.atomic():
        tomada = Aprobacion.objects.filter(
            pk=aprobacion.pk, estado=EstadoAprobacion.PENDIENTE, caduca_en__gt=ahora
        ).update(estado=estado, decidida_por=usuario, decidida_en=ahora, motivo=motivo)
        aprobacion.refresh_from_db()
        if not tomada:
            if aprobacion.estado == EstadoAprobacion.PENDIENTE:
                raise ValidationError("La aprobación ya caducó.")
            raise ValidationError(f"La aprobación ya está «{aprobacion.get_estado_display().lower()}».")
        seguir = esperas.resolver(aprobacion, usuario)
    if seguir:
        pk = aprobacion.ejecucion_id
        transaction.on_commit(lambda: motor.despachar(EjecucionDeRegla.objects.get(pk=pk)))
    return aprobacion


def aprobar(usuario, aprobacion_id: int, motivo: str = "") -> Aprobacion:
    """La ejecución sigue desde el paso siguiente, con `{{aprobacion.decision}}` «aprobada»."""
    return _decidir(usuario, aprobacion_id, EstadoAprobacion.APROBADA, motivo)


def rechazar(usuario, aprobacion_id: int, motivo: str) -> Aprobacion:
    """La ejecución termina cancelada con el motivo."""
    if not motivo.strip():
        raise ValidationError({"motivo": ["Rechazar lleva motivo."]})
    return _decidir(usuario, aprobacion_id, EstadoAprobacion.RECHAZADA, motivo.strip())


def cancelar(ejecucion: EjecucionDeRegla, usuario=None) -> EjecucionDeRegla:
    """Pendiente, esperando o en aprobación → cancelada; sus aprobaciones pendientes quedan canceladas. Una que ya
    corre no se corta a la mitad."""
    vivas = (Estado.PENDIENTE, Estado.ESPERANDO, Estado.APROBACION)
    ahora = contexto.ahora()
    motivo = f"Cancelada por {usuario.get_username()}." if usuario is not None else "Cancelada."
    with transaction.atomic():
        # Primero la aprobación y luego la ejecución, el mismo orden que decidir y caducar.
        Aprobacion.objects.filter(ejecucion=ejecucion, estado=EstadoAprobacion.PENDIENTE).update(
            estado=EstadoAprobacion.CANCELADA, decidida_en=ahora
        )
        if not EjecucionDeRegla.objects.filter(pk=ejecucion.pk, estado__in=vivas).update(
            estado=Estado.CANCELADA, error=motivo, terminada=ahora, reanudar_en=None
        ):
            ejecucion.refresh_from_db()
            raise ValidationError(
                "Solo se cancela una ejecución pendiente, en espera o en aprobación; esta está "
                f"«{ejecucion.get_estado_display().lower()}»."
            )
    ejecucion.refresh_from_db()
    return ejecucion
