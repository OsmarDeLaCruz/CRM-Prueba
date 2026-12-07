"""`manage.py recalcular_existencias [--corregir]`: reconstruye el saldo de inventario desde el libro de movimientos
y dice en qué difiere el guardado. Sin diferencias, el saldo materializado dice la verdad; con `--corregir`, lo deja
como dice el libro (con su registro en la bitácora). Sale con código 1 si encontró diferencias y no las corrigió, para
que un cron lo note."""

from django.core.management.base import BaseCommand, CommandError

from djangom.catalogo.models import Producto
from djangom.inventario.models import Almacen
from djangom.inventario.servicios import n, recalcular_existencias


class Command(BaseCommand):
    help = "Reconstruye las existencias desde el libro de movimientos y reporta (o corrige) las diferencias."

    def add_arguments(self, parser):
        parser.add_argument("--corregir", action="store_true", help="Deja el saldo como dice el libro.")

    def handle(self, *args, corregir=False, **opciones):
        diferencias = recalcular_existencias(corregir=corregir)
        if not diferencias:
            self.stdout.write("El saldo cuadra con el libro de movimientos.")
            return
        productos = dict(
            Producto.objects.filter(pk__in={d.producto_id for d in diferencias}).values_list("pk", "codigo")
        )
        almacenes = dict(Almacen.objects.filter(pk__in={d.almacen_id for d in diferencias}).values_list("pk", "clave"))
        for d in diferencias:
            self.stdout.write(
                f"{productos.get(d.producto_id, d.producto_id)} en {almacenes.get(d.almacen_id, d.almacen_id)}: "
                f"{d.campo} guardado {n(d.guardado)}, el libro da {n(d.esperado)}"
            )
        total = len(diferencias)
        resumen = f"{total} diferencia{'s' if total != 1 else ''}"
        if corregir:
            self.stdout.write(f"{resumen}: corregidas.")
        else:
            self.stdout.write(f"{resumen}. Corre con --corregir para dejar el saldo como dice el libro.")
            raise CommandError(f"{resumen} entre el saldo y el libro.", returncode=1)
