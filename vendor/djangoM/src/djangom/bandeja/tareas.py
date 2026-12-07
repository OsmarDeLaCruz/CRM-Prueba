"""Trabajos de Procrastinate (mismo extra que automatizaciones). Solo llaman a `entrada`, `salida` y `mantenimiento`.

    INSTALLED_APPS = [..., "procrastinate.contrib.django", "djangom.bandeja"]
    python manage.py procrastinate worker
"""

from djangom.conf import ajuste

NAMESPACE = "djangom_bandeja"
TAREA_EVENTO = f"{NAMESPACE}:procesar_evento"
TAREA_ENVIO = f"{NAMESPACE}:enviar_mensaje"
TAREA_ADJUNTOS = f"{NAMESPACE}:descargar_adjuntos"
TAREA_BARRER = f"{NAMESPACE}:barrer"


def crear_blueprint():
    """Un blueprint nuevo por llamada: Procrastinate reescribe los nombres del que recibe al sumarlo a una app."""
    import procrastinate

    blueprint = procrastinate.Blueprint()

    @blueprint.periodic(cron=ajuste("BANDEJA_CRON", "* * * * *"))
    @blueprint.task(name="barrer", queueing_lock="djangom_bandeja_barrer")
    def barrer(timestamp: int):
        from .mantenimiento import barrer as correr

        return correr()

    @blueprint.task(name="procesar_evento", retry=False)
    def procesar_evento(evento_id: int):
        from .entrada import procesar

        return procesar(evento_id)

    @blueprint.task(name="enviar_mensaje", retry=False)
    def enviar_mensaje(mensaje_id: int):
        from .salida import enviar

        enviar(mensaje_id)

    @blueprint.task(name="descargar_adjuntos", retry=False)
    def descargar_adjuntos(mensaje_id: int):
        from .salida import descargar_adjuntos as correr

        correr(mensaje_id)

    return blueprint


def _app(app):
    if app is not None:
        return app
    from procrastinate.contrib.django import app as del_proyecto

    return del_proyecto


def _diferir(app, tarea: str, candado: str, lock: str | None = None, **argumentos) -> int:
    """El candado de cola evita dos trabajos esperando por lo mismo cuando `barrer` vuelve a encolar."""
    from procrastinate import exceptions

    try:
        return _app(app).configure_task(tarea, queueing_lock=candado, lock=lock).defer(**argumentos)
    except exceptions.AlreadyEnqueued:
        return 0


def encolar_evento(evento_id: int, *, app=None) -> int:
    return _diferir(app, TAREA_EVENTO, f"{NAMESPACE}:evento:{evento_id}", evento_id=evento_id)


def encolar_envio(mensaje_id: int, conversacion_id: int, *, app=None) -> int:
    """El `lock` por conversación manda sus mensajes de uno en uno, en orden."""
    return _diferir(app, TAREA_ENVIO, f"{NAMESPACE}:envio:{mensaje_id}", f"{NAMESPACE}:conv:{conversacion_id}",
                    mensaje_id=mensaje_id)  # fmt: skip


def encolar_adjuntos(mensaje_id: int, *, app=None) -> int:
    return _diferir(app, TAREA_ADJUNTOS, f"{NAMESPACE}:adjuntos:{mensaje_id}", mensaje_id=mensaje_id)
