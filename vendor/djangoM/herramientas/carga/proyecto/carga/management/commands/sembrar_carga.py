"""Siembra la base de carga y escribe las muestras y sesiones que leen los escenarios de k6.

    python manage.py sembrar_carga --modulos contactos,ventas --escala 1 --usuarios 500 --salida /datos

Siembra cada módulo una vez (y sus dependencias antes). Volver a correrlo con un módulo ya sembrado lo salta y
reutiliza sus muestras. Las sesiones se regeneran siempre: k6 las necesita vigentes.
"""

import importlib
import json
import random
import time
from pathlib import Path

from django.core.management.base import BaseCommand
from django.db import transaction

from carga.siembra import base


def orden(modulos):
    visto, salida = set(), []

    def visitar(m):
        if m in visto:
            return
        visto.add(m)
        for d in importlib.import_module(f"carga.siembra.{m}").DEPENDE:
            visitar(d)
        salida.append(m)

    for m in modulos:
        visitar(m)
    return salida


class Command(BaseCommand):
    help = "Siembra volumen de uso real y abre una sesión por usuario de carga."

    def add_arguments(self, parser):
        parser.add_argument("--modulos", required=True)
        parser.add_argument("--escala", type=float, default=1.0)
        parser.add_argument("--usuarios", type=int, default=500)
        parser.add_argument("--jefes", type=int, default=50)
        parser.add_argument("--salida", default="/datos")
        parser.add_argument("--semilla", type=int, default=7)

    def handle(self, *args, **o):
        salida = Path(o["salida"])
        salida.mkdir(parents=True, exist_ok=True)
        archivo = salida / "muestras.json"
        muestras = json.loads(archivo.read_text()) if archivo.exists() else {}
        jefes, vendedores = base.usuarios(o["usuarios"], o["jefes"])
        ctx = base.Contexto(o["escala"], random.Random(o["semilla"]), jefes, vendedores)
        for m in orden(o["modulos"].split(",")):
            if m in muestras:
                self.stdout.write(f"{m}: ya sembrado")
                continue
            inicio = time.monotonic()
            with transaction.atomic():
                muestras[m] = importlib.import_module(f"carga.siembra.{m}").sembrar(ctx)
            archivo.write_text(json.dumps(muestras))
            self.stdout.write(f"{m}: {time.monotonic() - inicio:.0f} s")
        (salida / "sesiones.json").write_text(json.dumps(base.sesiones(jefes + vendedores)))
        self.stdout.write(f"sesiones: {len(jefes) + len(vendedores)}")
