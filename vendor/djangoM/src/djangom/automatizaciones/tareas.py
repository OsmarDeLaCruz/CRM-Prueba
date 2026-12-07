"""Trabajos de Procrastinate (extra `automatizaciones`). Solo llaman al motor; la lógica vive en `motor.py`.

    INSTALLED_APPS = [..., "procrastinate.contrib.django", "djangom.automatizaciones"]
    python manage.py procrastinate worker      # el worker, un proceso más del CRM

`ready()` suma los trabajos a la app de Procrastinate del proyecto con el espacio de nombres «djangom_automatizaciones»:
`procesar_eventos` (periódico, cron de AUTOMATIZACIONES_CRON, cada minuto por defecto: corre `motor.tick`, que lee el
outbox y revisa los disparadores programados y de fecha), `correr_ejecucion` y `contestar_mensaje` (el bot de la fase
G contesta un mensaje; un candado por conversación hace que sus turnos corran de uno en uno).
"""

from djangom.conf import ajuste

NAMESPACE = "djangom_automatizaciones"
TAREA_CORRER = f"{NAMESPACE}:correr_ejecucion"
TAREA_PROCESAR = f"{NAMESPACE}:procesar_eventos"
TAREA_CONTESTAR = f"{NAMESPACE}:contestar_mensaje"


def crear_blueprint():
    """Un blueprint nuevo por llamada: Procrastinate reescribe los nombres del que recibe al sumarlo a una app."""
    import procrastinate

    blueprint = procrastinate.Blueprint()

    @blueprint.periodic(cron=ajuste("AUTOMATIZACIONES_CRON", "* * * * *"))
    @blueprint.task(name="procesar_eventos", queueing_lock="djangom_automatizaciones_procesar")
    def procesar_eventos(timestamp: int):
        from .models import EjecucionDeRegla
        from .motor import pendientes_vencidas, tick

        resumen = tick()
        # Una ejecución que quedó pendiente sin trabajo (el encolado se perdió) se vuelve a encolar.
        for pk in EjecucionDeRegla.objects.filter(pendientes_vencidas()).values_list("pk", flat=True)[:200]:
            encolar(pk)
        return resumen

    @blueprint.task(name="correr_ejecucion", retry=False)
    def correr_ejecucion(ejecucion_id: int):
        from .motor import correr

        return correr(ejecucion_id).estado

    @blueprint.task(name="contestar_mensaje", retry=False)
    def contestar_mensaje(mensaje_id: int):
        from .chatbot import contestar

        respuesta = contestar(mensaje_id)
        return None if respuesta is None else respuesta.pk

    return blueprint


def encolar(ejecucion_id: int, *, app=None) -> int:
    """Encola `correr_ejecucion`. `app` es para las pruebas (un App con InMemoryConnector); por defecto, la del
    proyecto. El candado por ejecución evita dos trabajos en cola para la misma."""
    from procrastinate import exceptions

    if app is None:
        from procrastinate.contrib.django import app
    try:
        return app.configure_task(TAREA_CORRER, queueing_lock=f"{NAMESPACE}:{ejecucion_id}").defer(
            ejecucion_id=ejecucion_id
        )
    except exceptions.AlreadyEnqueued:
        return 0


def encolar_respuesta(mensaje_id: int, conversacion_id: int, *, app=None) -> int:
    """Encola `contestar_mensaje`. El `lock` por conversación hace que dos mensajes seguidos del mismo cliente se
    contesten en orden y no a la vez (el segundo encuentra ya contestado lo que el primero tomó)."""
    if app is None:
        from procrastinate.contrib.django import app
    return app.configure_task(TAREA_CONTESTAR, lock=f"{NAMESPACE}:chatbot:{conversacion_id}").defer(
        mensaje_id=mensaje_id
    )
