"""Por cada app de djangom instalada, las llaves de DJANGOM que requiere y faltan, y los middleware recomendados que no
están en MIDDLEWARE. Cada app los declara en su AppConfig (ver djangom.despliegue.requisitos).

    python manage.py djangom_check              # código 1 si falta una llave requerida
    python manage.py djangom_check --estricto   # también si falta un middleware recomendado

No toca la base: sirve en local, en CI y antes del primer migrate.
"""

from django.core.management.base import BaseCommand, CommandError

from djangom.despliegue import requisitos


class Command(BaseCommand):
    help = "Llaves de DJANGOM requeridas y middleware recomendados de las apps de djangom instaladas."

    def add_arguments(self, parser):
        parser.add_argument("--estricto", action="store_true", help="Un middleware que falta también hace fallar.")

    def handle(self, *args, **opciones):
        faltan = requisitos.faltantes()
        llaves = [f for f in faltan if f.tipo == "llave"]
        middleware = [f for f in faltan if f.tipo == "middleware"]
        for f in llaves:
            self.stdout.write(self.style.ERROR(f"[falta]  {f.app}: DJANGOM['{f.nombre}'] — {f.motivo}"))
        for f in middleware:
            self.stdout.write(self.style.WARNING(f"[aviso]  {f.app}: {f.nombre} no está en MIDDLEWARE."))
        apps = len(requisitos.apps_djangom())
        resumen = f"{apps} apps de djangom, {len(llaves)} llaves faltantes, {len(middleware)} middleware faltantes."
        if llaves or (opciones["estricto"] and middleware):
            raise CommandError(resumen)
        self.stdout.write(self.style.SUCCESS(resumen))
