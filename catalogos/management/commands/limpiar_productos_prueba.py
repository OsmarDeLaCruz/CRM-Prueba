"""Retira los productos INCOHERENTES antes de cargar el inventario real (carga de inventario IFB, tarea 22 del 30 nov).

Solo toca los que no tienen sentido; el resto del catálogo se queda. Es incoherente el producto que:
- no tiene descripción, o su descripción es la misma clave, o tiene menos de 3 letras o solo símbolos y números;
- su clave o su descripción dicen que es de prueba (prueba, test, demo, ejemplo, sample, lorem, asdf, xxx);
- su clave trae espacios o caracteres que no son de una clave (solo letras, números, guion, punto, diagonal y guion bajo).

    manage.py limpiar_productos_prueba                       # solo informe: cuáles, por qué y qué se haría con cada uno
    manage.py limpiar_productos_prueba --prefijo DEMO-       # solo los de esa clave
    manage.py limpiar_productos_prueba --aplicar             # lo hace (en producción pide además --confirmo)

Un producto incoherente que nunca tuvo movimientos de inventario ni documentos se BORRA. El kardex de djangoM no se reescribe ni se
borra (un movimiento solo se corrige con un reverso), y los documentos emitidos conservan su producto: esos se DESACTIVAN
(dejan de ofrecerse y de contarse, y su clave sigue ocupada). Si una clave de la carga real coincide con la de uno
desactivado, la carga lo actualiza en lugar de crear otro: conviene revisar el informe antes.
"""

import re

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import ProtectedError
from djangom.catalogo import servicios as catalogo
from djangom.catalogo.models import Producto
from djangom.inventario.models import Movimiento


class _Deshacer(Exception):
    pass


PALABRAS_DE_PRUEBA = re.compile(r"(?<![a-z0-9])(prueba|pruebas|test|demo|ejemplo|sample|lorem|asdf|xxx+)(?![a-z0-9])", re.I)
CLAVE_VALIDA = re.compile(r"^[A-Z0-9][A-Z0-9./_-]*$", re.I)


def motivos(producto) -> list[str]:
    """Por qué un producto no es coherente (vacío si lo es)."""
    clave, nombre = (producto.codigo or "").strip(), " ".join((producto.nombre or "").split())
    razones = []
    if not nombre:
        razones.append("sin descripción")
    elif nombre.casefold() == clave.casefold():
        razones.append("su descripción es solo la clave")
    elif len(nombre) < 3 or not re.search(r"[A-Za-zÁÉÍÓÚÜÑáéíóúüñ]", nombre):
        razones.append("descripción sin sentido (muy corta o sin letras)")
    if PALABRAS_DE_PRUEBA.search(clave) or PALABRAS_DE_PRUEBA.search(nombre):
        razones.append("dice que es de prueba")
    if not CLAVE_VALIDA.match(clave):
        razones.append("clave con espacios o caracteres raros")
    return razones


def clasificar(productos):
    """([a borrar], [a desactivar], [ya inactivos con historia]) de los incoherentes, sin tocar nada."""
    productos = [p for p in productos if motivos(p)]
    con_movimientos = set(Movimiento.objects.filter(producto__in=productos).values_list("producto_id", flat=True))
    borrar, desactivar, quietos = [], [], []
    for p in productos:
        if p.pk in con_movimientos or _tiene_documentos(p):
            (desactivar if p.activo else quietos).append(p)
        else:
            borrar.append(p)
    return borrar, desactivar, quietos


def _tiene_documentos(producto) -> bool:
    """Si algo lo apunta (cotización, orden, remisión, apartado…): lo averigua intentando borrar y deshaciendo."""
    try:
        with transaction.atomic():
            Producto.objects.get(pk=producto.pk).delete()  # otra instancia: delete() deja sin pk a la que borra
            raise _Deshacer
    except ProtectedError:
        return True
    except _Deshacer:
        return False


class Command(BaseCommand):
    help = "Borra (o desactiva, si ya tienen historia) los productos incoherentes antes de cargar el inventario real."

    def add_arguments(self, parser):
        parser.add_argument("--prefijo", default="", help="Solo los productos cuya clave empieza así.")
        parser.add_argument("--aplicar", action="store_true", help="Hacerlo de verdad (sin esto solo informa).")
        parser.add_argument("--confirmo", action="store_true",
                            help="Obligatorio con --aplicar fuera de DEBUG: confirma que es la base correcta.")  # fmt: skip

    def handle(self, *args, prefijo="", aplicar=False, confirmo=False, **opciones):
        if aplicar and not settings.DEBUG and not confirmo:
            raise CommandError("Fuera de DEBUG, --aplicar pide también --confirmo (revisa antes el informe).")
        todos = list(Producto.objects.filter(codigo__startswith=prefijo.upper()).order_by("codigo"))
        borrar, desactivar, quietos = clasificar(todos)
        base = settings.DATABASES["default"]
        self.stdout.write(f"Base: {base['ENGINE'].rsplit('.', 1)[-1]} · {base.get('NAME')}")
        self.stdout.write(f"Productos revisados: {len(todos)} · incoherentes: {len(borrar) + len(desactivar) + len(quietos)}")
        self.stdout.write(f"  Se borrarían (sin historia): {len(borrar)}")
        self.stdout.write(f"  Se desactivarían (con kardex o documentos): {len(desactivar)}")
        self.stdout.write(f"  Ya inactivos con historia (se quedan): {len(quietos)}")
        for accion, lista in (("borrar", borrar), ("desactivar", desactivar)):
            for p in lista:
                self.stdout.write(f"    {accion} {p.codigo!r} · {p.nombre[:40]!r} · {'; '.join(motivos(p))}")
        if not aplicar:
            self.stdout.write(self.style.WARNING("Informe solamente: nada cambió. Usa --aplicar para hacerlo."))
            return
        with transaction.atomic():
            for p in borrar:
                p.delete()
            for p in desactivar:
                catalogo.actualizar_producto(p, {"activo": False}, None, nota="Producto incoherente retirado antes de la "
                                                                              "carga del inventario real.")  # fmt: skip
        self.stdout.write(self.style.SUCCESS(f"Listo: {len(borrar)} borrados y {len(desactivar)} desactivados."))
