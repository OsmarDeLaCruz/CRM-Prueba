"""Manda a cada proyecto con `reporte_semanal` lo trabajado la semana anterior (lunes a domingo, zona del proyecto).

    python manage.py reporte_semanal                             # la semana anterior a hoy
    python manage.py reporte_semanal --dry-run                   # qué mandaría, sin mandar ni marcar (-v 2: el texto)
    python manage.py reporte_semanal --ahora 2026-11-09T09:00    # como si fuera ese momento (hora del proyecto)
    python manage.py reporte_semanal --proyecto 3                # solo ese proyecto

Se programa a diario (cron o tarea del despliegue, p. ej. 09:00): toda la semana calcula la misma semana anterior, así
que lo que falló el lunes sale al día siguiente. Idempotente por `EnvioReporte` (proyectos.reporte.reporte_semanal).
Si algún envío falla termina con error para que el programador lo marque; correrlo otra vez no duplica lo que salió.
"""

from datetime import datetime

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from ...models import EnvioReporte
from ...reporte import (
    MOTIVOS,
    Resultado,
    correo_reporte,
    datos_reporte,
    por_mandar,
    reporte_semanal,
    semana_anterior,
    zona,
)  # fmt: skip


class Command(BaseCommand):
    help = "Manda por correo a cada cliente con reporte semanal las horas de la semana anterior."

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Muestra qué se mandaría, sin mandar ni marcar.")
        parser.add_argument("--ahora", help="Momento a simular, ISO 8601 (sin zona: la del proyecto).")
        parser.add_argument("--proyecto", type=int, help="Solo este proyecto (por su ID).")

    def handle(self, *args, **opciones):
        lunes = semana_anterior(self._ahora(opciones.get("ahora")))
        proyectos = por_mandar()
        if opciones.get("proyecto") is not None:
            proyectos = proyectos.filter(pk=opciones["proyecto"])
            if not proyectos.exists():
                raise CommandError(
                    f"El proyecto {opciones['proyecto']} no existe o no tiene el reporte semanal activo."
                )
        self.stdout.write(f"Semana del {lunes:%d/%m/%Y}.")
        if opciones["dry_run"]:
            self._simular(proyectos, lunes, opciones["verbosity"])
            return
        enviados = saltados = errores = 0
        for proyecto in proyectos:
            try:
                resultado = reporte_semanal(proyecto, lunes)
            except Exception as exc:  # SMTP caído, credenciales, destinatario rechazado…
                errores += 1
                self.stderr.write(f"  «{proyecto}»: no se pudo enviar ({exc}).")
                continue
            if resultado == Resultado.ENVIADO:
                enviados += 1
                self.stdout.write(f"  {proyecto.destinatario_reporte}: enviado «{proyecto}».")
            else:
                saltados += 1
                self.stdout.write(f"  «{proyecto}»: se salta, {MOTIVOS[resultado]}.")
        resumen = f"Reporte semanal: {enviados} enviados, {saltados} saltados, {errores} con error."
        if errores:
            raise CommandError(resumen)
        self.stdout.write(self.style.SUCCESS(resumen))

    def _simular(self, proyectos, lunes, verbosidad):
        for proyecto in proyectos:
            datos = datos_reporte(proyecto, lunes)
            if not proyecto.destinatario_reporte:
                motivo = MOTIVOS[Resultado.SIN_CORREO]
            elif not datos.dias:
                motivo = MOTIVOS[Resultado.SIN_HORAS]
            elif EnvioReporte.objects.filter(proyecto=proyecto, semana=lunes).exists():
                motivo = MOTIVOS[Resultado.YA_ENVIADO]
            else:
                correo = correo_reporte(proyecto, lunes, datos)
                self.stdout.write(f"  {proyecto.destinatario_reporte}: {correo.subject} ({datos.horas} h)")
                if verbosidad >= 2:
                    self.stdout.write(correo.body)
                continue
            self.stdout.write(f"  «{proyecto}»: se saltaría, {motivo}.")
        self.stdout.write(self.style.WARNING("Simulación: no se mandó ni se marcó nada."))

    def _ahora(self, valor: str | None):
        if not valor:
            return timezone.now()
        try:
            momento = datetime.fromisoformat(valor)
        except ValueError:
            raise CommandError("--ahora debe ser ISO 8601, p. ej. 2026-11-09T09:00.") from None
        return timezone.make_aware(momento, zona()) if timezone.is_naive(momento) else momento
