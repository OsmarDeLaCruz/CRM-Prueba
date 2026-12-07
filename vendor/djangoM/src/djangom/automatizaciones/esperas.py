"""Los pasos que detienen una ejecución (fase C): «esperar» y «aprobacion», y el barrido que las retoma.

No hay sleep ni trabajo en cola durmiendo: la ejecución queda `esperando` (o `aprobacion`) con `reanudar_en` y su
`paso_actual` ya en el paso siguiente. `reanudar_vencidas`, que corre al principio de cada `motor.procesar_eventos`
(el trabajo periódico y el modo en línea), vuelve a pendiente las esperas vencidas y aplica `al_caducar` a las
aprobaciones caducadas.

Orden de candados: toda escritura toca primero la Aprobacion y después la EjecucionDeRegla (decidir, caducar y
cancelar), con updates condicionados; así dos decisiones a la vez no ganan las dos ni se bloquean entre sí.
"""

import logging
from datetime import timedelta

from django.core.exceptions import ValidationError
from django.db import transaction

from djangom import contexto
from djangom.acciones.models import CuentaDeServicio
from djangom.conf import ajuste

from . import avisos
from .condiciones import ErrorDeRegla, sustituir
from .esquema import fecha_iso
from .models import Aprobacion, Aviso, EjecucionDeRegla, Estado, EstadoAprobacion, PasoEjecutado

log = logging.getLogger(__name__)

LOTE = 200


def espera_max_dias() -> int:
    return int(ajuste("AUTOMATIZACIONES_ESPERA_MAX_DIAS", 365))


def enlace_de(aprobacion: Aprobacion) -> str:
    plantilla = str(ajuste("AUTOMATIZACIONES_APROBACION_ENLACE", "/automatizaciones/aprobaciones/{id}/"))
    return plantilla.format(id=aprobacion.pk)[:500]


def _detener(ejecucion: EjecucionDeRegla, orden: int, variables: dict, estado: str, reanudar) -> None:
    ejecucion.paso_actual = orden + 1
    ejecucion.variables = variables
    ejecucion.estado = estado
    ejecucion.reanudar_en = reanudar
    ejecucion.save(update_fields=["paso_actual", "variables", "estado", "reanudar_en"])


def paso_esperar(ejecucion, orden, paso, variables):
    """True si sigue de inmediato (un «hasta» ya pasado); None si la ejecución quedó esperando o falló."""
    from .motor import _guardar_salida, _terminar

    ahora = contexto.ahora()
    try:
        if paso.get("duracion"):
            d = paso["duracion"]
            reanudar = ahora + timedelta(days=d.get("dias", 0), hours=d.get("horas", 0), minutes=d.get("minutos", 0))
        else:
            valor = sustituir(paso.get("hasta", ""), variables)
            reanudar = fecha_iso(valor)
            if reanudar is None:
                raise ErrorDeRegla(f"`hasta` no es una fecha ISO: {str(valor)[:60]!r}.")
        tope = espera_max_dias()
        if reanudar - ahora > timedelta(days=tope):
            raise ErrorDeRegla(f"La espera pasa el tope de {tope} días.")
    except ErrorDeRegla as error:
        PasoEjecutado.objects.create(ejecucion=ejecucion, orden=orden, tipo="esperar", entrada=paso, error=str(error))
        return _terminar(ejecucion, Estado.FALLIDA, f"Paso {orden + 1} (esperar): {error}")
    salida = {"reanudar_en": reanudar.isoformat(), "inmediata": reanudar <= ahora}
    PasoEjecutado.objects.create(ejecucion=ejecucion, orden=orden, tipo="esperar", entrada=paso, salida=salida)
    _guardar_salida(variables, orden, "esperar", salida)
    if salida["inmediata"]:
        return True
    _detener(ejecucion, orden, variables, Estado.ESPERANDO, reanudar)
    return None


def aprobadores(ejecucion, paso: dict) -> list:
    """Las personas activas de `usuarios` y del rol, sin la cuenta de la regla ni ninguna otra cuenta de servicio: una
    aprobación es decisión de una persona."""
    personas = avisos.destinatarios(paso.get("usuarios") or [], paso.get("rol"))
    servicio = set(
        CuentaDeServicio.objects.filter(usuario_id__in=[p.pk for p in personas]).values_list("usuario_id", flat=True)
    )
    servicio.add(ejecucion.regla.cuenta_id)
    return [p for p in personas if p.pk not in servicio]


def paso_aprobacion(ejecucion, orden, paso, variables):
    """Crea la Aprobacion (una por paso) y un Aviso a cada aprobador; la ejecución queda en aprobación. None siempre."""
    from .motor import _terminar

    try:
        titulo = str(sustituir(paso.get("titulo", ""), variables))[:200]
        texto = str(sustituir(paso.get("texto", ""), variables))[:4000]
        horas = int(paso.get("caduca_horas", 72))
        tope = espera_max_dias()
        if horas > tope * 24:
            raise ErrorDeRegla(f"`caduca_horas` pasa el tope de {tope} días.")
        personas = aprobadores(ejecucion, paso)
        if not personas:
            raise ErrorDeRegla("No hay a quién pedir la aprobación: ninguna persona activa en `usuarios` ni en el rol.")
    except ErrorDeRegla as error:
        PasoEjecutado.objects.create(ejecucion=ejecucion, orden=orden, tipo="aprobacion", entrada=paso,
                                     error=str(error))  # fmt: skip
        return _terminar(ejecucion, Estado.FALLIDA, f"Paso {orden + 1} (aprobación): {error}")
    with transaction.atomic():
        aprobacion, nueva = Aprobacion.objects.get_or_create(
            ejecucion=ejecucion, orden=orden,
            defaults={"titulo": titulo, "texto": texto, "al_caducar": paso.get("al_caducar", "rechazar"),
                      "caduca_en": contexto.ahora() + timedelta(hours=horas)},
        )  # fmt: skip
        if nueva:  # retomar tras una caída no vuelve a avisar
            aprobacion.aprobadores.set(personas)
            Aviso.objects.bulk_create(
                Aviso(usuario=u, titulo=titulo, texto=texto, enlace=enlace_de(aprobacion), ejecucion=ejecucion)
                for u in personas
            )
        salida = {"aprobacion": aprobacion.pk, "aprobadores": sorted(aprobacion.aprobadores.values_list("pk", flat=True)),
                  "caduca_en": aprobacion.caduca_en.isoformat()}  # fmt: skip
        PasoEjecutado.objects.create(ejecucion=ejecucion, orden=orden, tipo="aprobacion", entrada=paso, salida=salida)
        _detener(ejecucion, orden, variables, Estado.APROBACION, aprobacion.caduca_en)
    return None


def resolver(aprobacion: Aprobacion, persona=None) -> bool:
    """Con la Aprobacion ya decidida o caducada (y dentro de una transacción): deja la decisión en las variables y
    retoma la ejecución (aprobada, o caducada con «continuar») o la cancela. True si hay que despacharla. Lanza
    ValidationError si la ejecución ya no espera esta aprobación."""
    from .motor import _guardar_salida

    ejecucion = EjecucionDeRegla.objects.get(pk=aprobacion.ejecucion_id)
    datos = {
        "id": aprobacion.pk,
        "decision": aprobacion.estado,
        "decidida_por": persona.get_username() if persona is not None else None,
        "decidida_por_id": persona.pk if persona is not None else None,
        "motivo": aprobacion.motivo,
    }
    variables = ejecucion.variables or {}
    variables.setdefault("pasos", [])
    variables["aprobacion"] = datos
    _guardar_salida(variables, aprobacion.orden, "aprobacion", datos)
    seguir = aprobacion.estado == EstadoAprobacion.APROBADA or (
        aprobacion.estado == EstadoAprobacion.CADUCADA and aprobacion.al_caducar == "continuar"
    )
    cambios = {"estado": Estado.PENDIENTE, "reanudar_en": None, "variables": variables}
    if not seguir:
        if aprobacion.estado == EstadoAprobacion.RECHAZADA:
            motivo = f"Rechazada por {datos['decidida_por']}: {aprobacion.motivo}"
        else:
            motivo = "La aprobación caducó sin decisión."
        cambios.update(estado=Estado.CANCELADA, error=motivo[:4000], terminada=contexto.ahora())
    if not EjecucionDeRegla.objects.filter(pk=ejecucion.pk, estado=Estado.APROBACION).update(**cambios):
        raise ValidationError("La ejecución ya no espera esta aprobación.")
    paso = PasoEjecutado.objects.filter(ejecucion=ejecucion, orden=aprobacion.orden, tipo="aprobacion").last()
    if paso is not None:
        paso.salida = {**(paso.salida or {}), **datos}
        paso.save(update_fields=["salida"])
    return seguir


def caducar(pk: int, ahora) -> bool:
    from .motor import despachar

    with transaction.atomic():
        tomada = Aprobacion.objects.filter(pk=pk, estado=EstadoAprobacion.PENDIENTE, caduca_en__lte=ahora).update(
            estado=EstadoAprobacion.CADUCADA, decidida_en=ahora
        )
        if not tomada:
            return False
        aprobacion = Aprobacion.objects.get(pk=pk)
        try:
            with transaction.atomic():
                seguir = resolver(aprobacion)
        except ValidationError:
            # La ejecución ya no está en aprobación (se canceló por otro camino): la aprobación queda cancelada y el
            # barrido no la vuelve a ver.
            Aprobacion.objects.filter(pk=pk).update(estado=EstadoAprobacion.CANCELADA)
            seguir = False
    if seguir:
        despachar(EjecucionDeRegla.objects.get(pk=aprobacion.ejecucion_id))
    return True


def reanudar_vencidas(ahora=None) -> int:
    """Vuelve a pendiente (y despacha) las esperas vencidas y aplica `al_caducar` a las aprobaciones caducadas. Cada
    una se toma con un update condicionado: dos barridos a la vez no la retoman dos veces."""
    from .motor import despachar

    ahora = ahora or contexto.ahora()
    hechas = 0
    vencidas = EjecucionDeRegla.objects.filter(estado=Estado.ESPERANDO, reanudar_en__lte=ahora)
    for pk in list(vencidas.values_list("pk", flat=True)[:LOTE]):
        if EjecucionDeRegla.objects.filter(pk=pk, estado=Estado.ESPERANDO).update(
            estado=Estado.PENDIENTE, reanudar_en=None
        ):
            hechas += 1
            despachar(EjecucionDeRegla.objects.get(pk=pk))
    caducadas = Aprobacion.objects.filter(estado=EstadoAprobacion.PENDIENTE, caduca_en__lte=ahora)
    for pk in list(caducadas.values_list("pk", flat=True)[:LOTE]):
        hechas += caducar(pk, ahora)
    return hechas
