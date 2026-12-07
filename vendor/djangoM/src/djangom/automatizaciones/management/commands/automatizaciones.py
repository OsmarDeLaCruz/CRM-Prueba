"""Motor de automatizaciones a mano, útil en local sin worker:

python manage.py automatizaciones procesar            # un tick: outbox, programados y fechas; corre (o encola) lo que dispare
python manage.py automatizaciones purgar [--dias N]   # borra del outbox lo viejo y ya leído (AUTOMATIZACIONES_RETENCION_DIAS)
python manage.py automatizaciones sincronizar_flujos  # crea o pone al día la Regla de cada @flujo (corre también al migrar)
"""

from django.core.management.base import BaseCommand

from djangom.automatizaciones import flujos, motor
from djangom.automatizaciones.purga import purgar_eventos


class Command(BaseCommand):
    help = "Corre una vez el tick de las automatizaciones (procesar), purga el outbox viejo (purgar) o sincroniza las reglas de los flujos en Python (sincronizar_flujos)."

    def add_arguments(self, parser):
        parser.add_argument("orden", choices=["procesar", "purgar", "sincronizar_flujos"])
        parser.add_argument("--dias", type=int, default=None, help="Retención en días (purgar).")

    def handle(self, *args, **opciones):
        if opciones["orden"] == "purgar":
            self.stdout.write(f"{purgar_eventos(opciones['dias'])} eventos borrados del outbox.")
            return
        if opciones["orden"] == "sincronizar_flujos":
            resumen = flujos.sincronizar()
            for clave in ("creadas", "actualizadas", "pausadas", "sin_cuenta"):
                self.stdout.write(f"{clave}: {', '.join(resumen[clave]) or '-'}")
            return
        resumen = motor.tick()
        modo = "en línea" if motor.en_linea() else "encoladas"
        self.stdout.write(f"{resumen['eventos']} eventos leídos, {resumen['disparos']} ejecuciones nuevas ({modo}).")
