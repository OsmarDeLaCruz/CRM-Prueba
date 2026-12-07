"""Carga los datos de la base anterior (Supabase) desde el respaldo `Supa_respaldo/datos/`.

    manage.py importar_supabase --simular                 # hace todo y deshace: solo el informe
    manage.py importar_supabase --bloque 1                # un bloque
    manage.py importar_supabase                           # todos los bloques

Se puede repetir: lo que ya llegó se salta (EquivalenciaSupabase). Cada fila va en su propia transacción; con --simular todo el bloque va en una que se deshace.
"""

from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from nucleo.importacion_supabase import (
    bloque1,
    bloque2,
    bloque3,
    bloque4,
    bloque5,
    bloque6,
    bloque7,
    bloque8,
    bloque9,
    bloque10,
)
from nucleo.importacion_supabase.base import Contexto, Informe, Origen

BLOQUES = {
    1: ("empresas, catálogos, productos e inventario", bloque1.importar),
    2: ("clientes y proveedores", bloque2.importar),
    3: ("comercial: catálogos, levantamientos, cotizaciones y oportunidades", bloque3.importar),
    4: ("operación: órdenes de trabajo, remisiones y actas de equipo", bloque4.importar),
    5: ("compras: solicitudes, órdenes de compra y recepciones", bloque5.importar),
    6: ("finanzas y bitácora de productos", bloque6.importar),
    7: ("almacén: apartados, tomas físicas y equivalencias", bloque7.importar),
    8: ("archivos de los buckets: fotos, firmas y documentos", bloque8.importar),
    9: ("usuarios: liga lo que quedó sin cuenta con las cuentas de ahora", bloque9.importar),
    10: ("bitácora de auditoría de la base anterior", bloque10.importar),
}


class _Deshacer(Exception):
    pass


class Command(BaseCommand):
    help = "Importa los datos de Supabase (respaldo en .jsonl) al esquema actual, por bloques."

    def add_arguments(self, parser):
        parser.add_argument("--origen", default=str(Path(settings.BASE_DIR) / "Supa_respaldo" / "datos"))
        parser.add_argument("--bloque", type=int, action="append", choices=sorted(BLOQUES))
        parser.add_argument("--cuentas-de-supabase", action="store_true",
                            help="Bloque 9: crea, inactivas y sin contraseña, las cuentas de los perfiles de Supabase que no tienen cuenta.")
        parser.add_argument("--simular", action="store_true", help="No guarda nada: solo el informe.")

    def handle(self, *args, origen, bloque, simular, cuentas_de_supabase=False, **opciones):
        carpeta = Path(origen)
        if not carpeta.is_dir():
            raise CommandError(f"No existe la carpeta del respaldo: {carpeta}")
        informe = Informe()
        for numero in bloque or sorted(BLOQUES):
            titulo, funcion = BLOQUES[numero]
            self.stdout.write(f"Bloque {numero}: {titulo}…")
            ctx = Contexto(Origen(carpeta), informe, opciones={"cuentas_de_supabase": cuentas_de_supabase})
            if not simular:
                funcion(ctx)  # sin transacción global: cada fila lleva la suya y, si se corta, se reanuda donde iba
                continue
            try:
                with transaction.atomic():
                    funcion(ctx)
                    raise _Deshacer
            except _Deshacer:
                pass
        for tabla, n in sorted(informe.creados.items()):
            self.stdout.write(f"  {tabla}: {n} {'por crear' if simular else 'creados'}")
        for tabla, n in sorted(informe.existentes.items()):
            self.stdout.write(f"  {tabla}: {n} ya estaban")
        for texto in informe.avisos[:50]:
            self.stdout.write(self.style.WARNING(f"  aviso: {texto}"))
        for texto in informe.errores:
            self.stdout.write(self.style.ERROR(f"  ERROR: {texto}"))
        if informe.errores:
            raise CommandError(f"{len(informe.errores)} filas no se pudieron importar.")
        self.stdout.write(self.style.SUCCESS("Simulación terminada." if simular else "Importación terminada."))
