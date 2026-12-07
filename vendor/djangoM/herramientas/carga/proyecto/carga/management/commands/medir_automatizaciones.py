"""Mide el tick del motor de automatizaciones (lo que el cron llama cada minuto) sobre la base sembrada.

    python manage.py medir_automatizaciones --ticks 20 --eventos 30

Dos fases de `--ticks` ticks cada una, con el reloj simulado a un minuto por tick (el cron de cada minuto dispara de
verdad en cada uno): en reposo (sin eventos nuevos, el caso de casi todos los minutos) y con `--eventos` eventos
nuevos por tick. Después mide `procesar_fechas` solo. Por tick: milisegundos, consultas y eventos leídos (lote y
repaso del margen). Escribe en la base: eventos, ejecuciones y avisos nuevos; úsese sobre una copia de carga.
"""

import random
import statistics
import time
from datetime import timedelta
from unittest import mock

from django.contrib.contenttypes.models import ContentType
from django.core.management.base import BaseCommand
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from carga.siembra.automatizaciones import EVENTOS
from djangom.acciones.models import Evento
from djangom.automatizaciones import motor
from djangom.automatizaciones.models import EjecucionDeRegla, Regla
from djangom.automatizaciones.programados import procesar_fechas
from djangom.contactos.models import Contacto


def _resumen(nombre: str, muestras: list[dict]) -> str:
    ms = [m["ms"] for m in muestras]
    consultas = [m["consultas"] for m in muestras]
    eventos = [m["eventos"] for m in muestras]
    disparos = [m["disparos"] for m in muestras]
    return (
        f"{nombre}: {len(muestras)} ticks  ms media {statistics.mean(ms):.0f} p50 {statistics.median(ms):.0f} "
        f"max {max(ms):.0f}  consultas media {statistics.mean(consultas):.0f} max {max(consultas)}  "
        f"eventos leidos media {statistics.mean(eventos):.1f} max {max(eventos)}  "
        f"disparos media {statistics.mean(disparos):.1f}"
    )


class Command(BaseCommand):
    help = "Tiempo, consultas y eventos leídos por tick del motor de automatizaciones, y el tiempo de procesar_fechas."

    def add_arguments(self, parser):
        parser.add_argument("--ticks", type=int, default=20)
        parser.add_argument("--eventos", type=int, default=30, help="eventos nuevos por tick en la fase con carga")
        parser.add_argument("--semilla", type=int, default=7)

    def _medir(self, funcion) -> dict:
        with CaptureQueriesContext(connection) as consultas:
            inicio = time.perf_counter()
            resumen = funcion()
            ms = (time.perf_counter() - inicio) * 1000
        return {"ms": ms, "consultas": len(consultas), "eventos": resumen.get("eventos", 0),
                "disparos": resumen.get("disparos", 0)}  # fmt: skip

    def _eventos_nuevos(self, azar, n: int, cuando, pks: list[int]) -> None:
        tipo = ContentType.objects.get_for_model(Contacto)
        nombres = azar.choices(list(EVENTOS), list(EVENTOS.values()), k=n)
        Evento.objects.bulk_create(
            Evento(nombre=nombre, content_type=tipo, object_id=str(pk), fecha=cuando,
                   datos={"accion": f"{nombre.split('.')[0]}.crear", "salida": {"id": pk, "texto": f"Registro {pk}"}})
            for nombre, pk in zip(nombres, azar.choices(pks, k=n), strict=True)
        )  # fmt: skip

    def handle(self, *args, **o):
        azar = random.Random(o["semilla"])
        pks = list(Contacto.objects.values_list("pk", flat=True)[:5000])
        base = timezone.now()
        antes = {
            "eventos": Evento.objects.count(),
            "reglas": Regla.objects.filter(activa=True).count(),
            "ejecuciones": EjecucionDeRegla.objects.count(),
        }
        self.stdout.write(
            f"base: {antes['eventos']} eventos, {antes['reglas']} reglas activas, {antes['ejecuciones']} ejecuciones"
        )
        reloj = {"i": 0}

        def ahora():
            return base + timedelta(minutes=reloj["i"])

        with mock.patch("django.utils.timezone.now", ahora):
            motor.tick()  # el primero paga cachés frías (permisos, content types): no cuenta
            for fase, nuevos in (("reposo", 0), (f"con {o['eventos']} eventos nuevos por tick", o["eventos"])):
                muestras = []
                for _ in range(o["ticks"]):
                    reloj["i"] += 1
                    if nuevos:
                        self._eventos_nuevos(azar, nuevos, ahora() - timedelta(seconds=5), pks)
                    muestras.append(self._medir(motor.tick))
                self.stdout.write(_resumen(fase, muestras))
            fechas = []
            for _ in range(o["ticks"]):
                reloj["i"] += 1
                fechas.append(self._medir(lambda: {"disparos": procesar_fechas()}))
            self.stdout.write(_resumen("procesar_fechas solo", fechas))
