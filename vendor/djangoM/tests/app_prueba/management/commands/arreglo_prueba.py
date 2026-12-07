"""Arreglo de prueba de tests/test_operacion_ssh.py: cambia el texto de las notas que empiezan con --prefijo."""

from djangom.acciones.arreglos import Arreglo
from tests.app_prueba.models import Nota


class Command(Arreglo):
    help = "Reemplaza el texto de las notas con --prefijo por --texto."
    permiso = "op_prueba.editar"

    def argumentos(self, parser):
        parser.add_argument("--prefijo", default="viejo")
        parser.add_argument("--texto", default="nuevo")

    def filas(self, prefijo, texto, **opciones):
        return Nota.objects.filter(texto__startswith=prefijo).order_by("pk")

    def aplicar(self, filas, usuario, prefijo, texto, **opciones):
        return filas.update(texto=texto)
