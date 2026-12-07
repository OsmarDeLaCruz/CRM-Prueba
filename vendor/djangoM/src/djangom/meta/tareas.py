"""El periódico de Procrastinate (mismo extra que automatizaciones). Sin cola, `manage.py meta_barrer` desde cron."""

from djangom.conf import ajuste

NAMESPACE = "djangom_meta"


def crear_blueprint():
    """Un blueprint nuevo por llamada: Procrastinate reescribe los nombres del que recibe al sumarlo a una app."""
    import procrastinate

    blueprint = procrastinate.Blueprint()

    @blueprint.periodic(cron=ajuste("META_CRON", "*/5 * * * *"))
    @blueprint.task(name="barrer", queueing_lock="djangom_meta_barrer")
    def barrer(timestamp: int):
        from .mantenimiento import barrer as correr

        correr()

    return blueprint
