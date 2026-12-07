"""Disparadores por tiempo: programado (cron) y fecha relativa. Los corre el tick (`motor.tick`), cada minuto en el
worker o a mano con `manage.py automatizaciones procesar`.

Programado. Cada regla guarda hasta qué minuto revisó su cron (`programado_hasta`). En cada tick se toma el último
minuto del cron que cae entre esa marca (o la activación) y ahora, y se dispara con la clave `cron:<minuto ISO>`. Si el
sistema estuvo caído y se perdieron varios minutos del cron, solo dispara el último: un «cada 5 minutos» tras una
caída de un día corre una vez, no 288. La clave hace inofensivo que dos ticks se crucen.

Fecha relativa. En cada tick se buscan los objetos del modelo, entre los que la cuenta de la regla ve, cuya fecha
`campo + dias` ya llegó pero no hace más de AUTOMATIZACIONES_FECHA_VENTANA_DIAS (7): activar una regla no dispara
sobre todo el histórico. La clave es `fecha:<pk>:<fecha del campo>`: si la fecha del objeto cambia, vuelve a contar.
El modelo tiene que estar en DJANGOM["AUTOMATIZACIONES_MODELOS_FECHA"], vacío por defecto:

    "AUTOMATIZACIONES_MODELOS_FECHA": {"ventas.venta": "ventas"}   # modelo -> módulo de permisos que lo protege
    "AUTOMATIZACIONES_MODELOS_FECHA": ["ventas.venta"]             # sin módulo: ver el límite en `modulo_de`
"""

import logging
from datetime import UTC, date, datetime, timedelta

from croniter import croniter
from django.apps import apps
from django.core.exceptions import FieldDoesNotExist
from django.db import models
from django.db.models import CharField, Exists, OuterRef, Value
from django.db.models.functions import Cast, Concat, ExtractDay, ExtractMonth, ExtractYear, LPad
from django.utils import timezone

from djangom import contexto, permisos
from djangom.acciones.salida import a_json
from djangom.conf import ajuste

from .condiciones import cumple
from .models import EjecucionDeRegla, Regla, TipoDisparador

log = logging.getLogger(__name__)


def _minuto(momento: datetime) -> datetime:
    return momento.replace(second=0, microsecond=0)


def ultimo_del_cron(expresion: str, desde: datetime | None, hasta: datetime) -> datetime | None:
    """El último minuto del cron en (desde, hasta], en la zona del proyecto; None si no hay ninguno."""
    local = timezone.localtime(_minuto(hasta))
    previo = croniter(expresion, local + timedelta(seconds=1)).get_prev(datetime)
    if desde is not None and previo <= desde:
        return None
    return previo


def procesar_programadas(ahora: datetime | None = None) -> int:
    from .motor import crear_disparo_de, despachar

    ahora = ahora or contexto.ahora()
    disparos = 0
    for regla in Regla.objects.filter(activa=True, disparador_tipo=TipoDisparador.PROGRAMADO):
        expresion = (regla.disparador_config or {}).get("cron", "")
        # Lo que pasó mientras estuvo pausada no cuenta: la marca es la más reciente entre la revisión y la activación.
        marcas = [m for m in (regla.programado_hasta, regla.activa_desde) if m is not None]
        if not marcas:  # activa sin fecha de activación (se activó a mano en la base): empieza a contar desde ahora
            Regla.objects.filter(pk=regla.pk).update(programado_hasta=_minuto(ahora))
            continue
        try:
            minuto = ultimo_del_cron(expresion, max(marcas), ahora)
        except (ValueError, KeyError) as error:  # un cron que se coló sin validar no detiene a las demás reglas
            log.warning("Regla %s: cron inválido %r: %s", regla.pk, expresion, error)
            continue
        if minuto is not None:
            variables = {"disparo": {"tipo": "programado", "fecha": minuto.isoformat()}}
            ejecucion = crear_disparo_de(regla, f"cron:{minuto.astimezone(UTC).strftime('%Y-%m-%dT%H:%MZ')}", variables)
            if ejecucion is not None:
                disparos += 1
                despachar(ejecucion)
        Regla.objects.filter(pk=regla.pk).update(programado_hasta=_minuto(ahora))
    return disparos


def modelos_fecha() -> dict[str, str | None]:
    """La lista blanca, como {"app_label.modelo": módulo o None}."""
    valor = ajuste("AUTOMATIZACIONES_MODELOS_FECHA", []) or []
    if isinstance(valor, dict):
        return {str(k).lower(): v or None for k, v in valor.items()}
    return {str(k).lower(): None for k in valor}


def modulo_de(etiqueta: str) -> str | None:
    """El módulo de permisos que protege el modelo, si el proyecto lo dijo en la lista blanca.

    shortcut: sin módulo, djangoM no sabe qué permiso pide el modelo: solo cuenta el alcance por fila de la cuenta
    (`permisos.visibles`) y que el modelo esté en la lista blanca, que es la decisión del proyecto. Darlo con módulo
    en cuanto el CRM lo sepa."""
    return modelos_fecha().get(etiqueta.lower())


def problemas_de_fecha(config: dict) -> list[str]:
    etiqueta = str(config.get("modelo", "")).lower()
    if etiqueta not in modelos_fecha():
        return [f"El modelo {etiqueta} no está en AUTOMATIZACIONES_MODELOS_FECHA."]
    try:
        modelo = apps.get_model(etiqueta)
    except (LookupError, ValueError):
        return [f"No existe el modelo {etiqueta}."]
    try:
        campo = modelo._meta.get_field(config.get("campo", ""))
    except FieldDoesNotExist:
        return [f"{etiqueta} no tiene el campo {config.get('campo')!r}."]
    if not (isinstance(campo, models.DateField) and campo.concrete):
        return [f"{etiqueta}.{campo.name} no es un campo de fecha."]
    return []


def variables_del_objeto(objeto) -> dict:
    """`id`, `texto`, `modelo` y los campos simples (sin relaciones; las llaves foráneas como `<campo>_id`)."""
    datos = {"id": a_json(objeto.pk), "texto": str(objeto), "modelo": objeto._meta.label_lower}
    for campo in objeto._meta.concrete_fields:
        if isinstance(campo, models.BinaryField | models.JSONField):
            continue
        nombre = campo.attname
        if nombre not in datos:
            datos[nombre] = a_json(getattr(objeto, nombre))
    return datos


def _fecha_de(valor) -> date | None:
    if isinstance(valor, datetime):
        return timezone.localtime(valor).date() if timezone.is_aware(valor) else valor.date()
    return valor


def _clave_sql(campo: str):
    """«fecha:<pk>:<AAAA-MM-DD>» en la base, igual que la arma procesar_fechas: año, mes y día por separado (el texto
    de una fecha depende del motor y de DateStyle). En un DateTimeField, Extract usa la zona actual, como _fecha_de."""

    def dos(parte):
        return LPad(Cast(parte, CharField()), 2, Value("0"))

    return Concat(
        Value("fecha:"), Cast("pk", CharField()), Value(":"), Cast(ExtractYear(campo), CharField()), Value("-"),
        dos(ExtractMonth(campo)), Value("-"), dos(ExtractDay(campo)), output_field=CharField(),
    )  # fmt: skip


def procesar_fechas(hoy: date | None = None) -> int:
    """Banco de carga 2026-10-31: cada tick leía la ventana entera con objetos completos y preguntaba por trozos qué
    ya se había disparado. Ahora lo ya disparado se descarta en la base (NOT EXISTS sobre la clave) y solo se arma
    objeto para lo pendiente."""
    from .motor import crear_disparo_de, despachar

    hoy = hoy or contexto.hoy()
    ventana = int(ajuste("AUTOMATIZACIONES_FECHA_VENTANA_DIAS", 7))
    disparos = 0
    for regla in Regla.objects.filter(activa=True, disparador_tipo=TipoDisparador.FECHA).select_related("cuenta"):
        config = regla.disparador_config or {}
        problemas = problemas_de_fecha(config)
        if problemas:  # la lista blanca cambió después de crear la regla: deja de disparar
            log.warning("Regla %s: %s", regla.pk, " ".join(problemas))
            continue
        etiqueta = config["modelo"].lower()
        modulo = modulo_de(etiqueta)
        if regla.cuenta is None or (modulo and not permisos.puede(regla.cuenta, f"{modulo}.ver")):
            continue
        dias = int(config.get("dias", 0))
        # campo + dias en [hoy - ventana, hoy]  ⇔  campo en [hoy - ventana - dias, hoy - dias]
        desde, hasta = hoy - timedelta(days=ventana + dias), hoy - timedelta(days=dias)
        modelo = apps.get_model(etiqueta)
        campo = modelo._meta.get_field(config["campo"])
        lookup = f"{campo.name}__date" if isinstance(campo, models.DateTimeField) else campo.name
        qs = permisos.visibles(regla.cuenta, modelo).filter(**{f"{lookup}__gte": desde, f"{lookup}__lte": hasta})
        hechas = EjecucionDeRegla.objects.filter(regla=regla, clave_disparo=OuterRef("_dm_clave"))
        qs = qs.alias(_dm_clave=_clave_sql(campo.name)).exclude(Exists(hechas))
        for objeto in qs.order_by("pk").iterator():
            fecha = _fecha_de(getattr(objeto, campo.attname))
            if fecha is None:
                continue
            clave = f"fecha:{objeto.pk}:{fecha.isoformat()}"
            if len(clave) > 120:
                continue
            variables = {
                "objeto": variables_del_objeto(objeto),
                "disparo": {"tipo": "fecha", "fecha": (fecha + timedelta(days=dias)).isoformat()},
            }
            if config.get("filtro"):
                try:
                    if not cumple(config["filtro"], variables):
                        continue
                except Exception as error:  # un objeto venenoso no detiene el barrido
                    log.warning("Regla %s: el filtro no se pudo evaluar sobre %s: %s", regla.pk, clave, error)
                    continue
            ejecucion = crear_disparo_de(regla, clave, variables)
            if ejecucion is not None:
                disparos += 1
                despachar(ejecucion)
    return disparos
