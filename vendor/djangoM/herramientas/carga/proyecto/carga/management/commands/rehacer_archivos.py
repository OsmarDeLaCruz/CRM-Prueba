"""Vuelve a escribir los archivos de adjuntos que falten en el storage (p. ej. tras recrear un contenedor sin volumen).

    python manage.py rehacer_archivos

Cada uno lleva la firma de su extensión, como en la siembra; el tamaño y el sha256 guardados ya no coinciden, y para
medir carga no importa.
"""

from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand

from carga.siembra.adjuntos import _contenido
from djangom.adjuntos.models import Adjunto


class Command(BaseCommand):
    help = "Reescribe los archivos de adjuntos que faltan."

    def handle(self, *args, **opciones):
        hechos = 0
        for pk, nombre in Adjunto.objects.values_list("pk", "archivo").iterator():
            storage = Adjunto._meta.get_field("archivo").storage
            if not nombre or storage.exists(nombre):
                continue
            extension = nombre.rsplit(".", 1)[-1].lower()
            storage.save(nombre, ContentFile(_contenido(extension if extension in ("pdf", "png") else "xlsx", pk, 200)))
            hechos += 1
        self.stdout.write(f"archivos reescritos: {hechos}")
