"""Comando base: un proyecto lo subclasea en dos líneas para tener `manage.py importar_x archivo.xlsx [--aplicar]`.

    # miapp/management/commands/importar_articulos.py
    from djangom.importar import ImportarCommand
    from miapp.importaciones import ImportarArticulos

    class Command(ImportarCommand):
        importacion = ImportarArticulos

Sin --aplicar solo revisa (la vista previa en texto) y no guarda nada. Con --aplicar guarda todo o nada; si hay filas
con error, se niega, salvo con --saltar-errores. Con --simular corre la importación entera y la deshace: los conteos y
errores exactos de --aplicar, sin guardar nada.
"""

from django.core.management.base import BaseCommand, CommandError

from .importacion import ErrorAlAplicar, ImportacionInvalida


class ImportarCommand(BaseCommand):
    importacion = None  # la clase Importacion del proyecto
    help = "Importa un Excel (.xlsx): sin --aplicar solo revisa; con --aplicar guarda todo o nada."

    def add_arguments(self, parser):
        parser.add_argument("archivo", help="Ruta del .xlsx")
        parser.add_argument("--aplicar", action="store_true", help="Guarda (todo o nada). Sin esto, solo revisa.")
        parser.add_argument(
            "--saltar-errores",
            action="store_true",
            help="Con --aplicar, guarda las filas buenas y salta las que tienen error.",
        )
        parser.add_argument(
            "--simular",
            action="store_true",
            help="Corre la importación entera y la deshace: los conteos exactos de --aplicar, sin guardar nada.",
        )
        parser.add_argument("--hoja", help="Nombre de la hoja (si no, la primera que tenga los encabezados).")

    def crear_importacion(self, opciones):
        if self.importacion is None:
            raise CommandError(f"{type(self).__module__}: falta `importacion = <clase Importacion>`.")
        importacion = self.importacion()
        if opciones.get("hoja"):
            importacion.hoja = opciones["hoja"]
        return importacion

    def handle(self, *args, **opciones):
        importacion = self.crear_importacion(opciones)
        resultado = importacion.validar(opciones["archivo"])
        if resultado.errores:
            raise CommandError(" ".join(resultado.errores) + " No se guardó nada.")
        self.stdout.write(f"Hoja «{resultado.hoja}» · encabezados en la fila {resultado.fila_encabezado}")
        self.stdout.write("Columnas reconocidas: " + ", ".join(c.nombre for c in resultado.columnas))
        if resultado.ignorados:
            self.stdout.write("No se leen: " + ", ".join(resultado.ignorados))
        for aviso in resultado.avisos:
            self.stdout.write(self.style.WARNING(aviso))
        for fila in resultado.filas:
            for aviso in fila.avisos:
                self.stdout.write(self.style.WARNING(f"Fila {fila.numero}: {aviso}"))
        for linea in resultado.lista_de_errores():
            self.stdout.write(self.style.ERROR(linea))
        if not opciones["aplicar"] and not opciones["simular"]:
            estilo = self.style.SUCCESS if resultado.valido else self.style.WARNING
            self.stdout.write(estilo(f"Revisión: {resultado.resumen()}"))
            self.stdout.write("No se guardó nada (usa --aplicar para guardar).")
            return
        correr = importacion.aplicar if opciones["aplicar"] else importacion.simular
        try:
            conteo = correr(resultado, saltar_errores=opciones["saltar_errores"])
        except ImportacionInvalida as error:
            raise CommandError(f"{error} No se guardó nada.") from None
        except ErrorAlAplicar as error:
            raise CommandError(str(error)) from None
        texto = (
            f"{'Importación terminada' if opciones['aplicar'] else 'Simulación'}: {conteo['nuevos']} nuevos · {conteo['actualizados']} actualizados · "
            f"{conteo['sin_cambios']} sin cambios"
        )
        if saltadas := len(resultado.con_error):
            texto += f" · {saltadas} con error, saltadas"
        self.stdout.write(self.style.SUCCESS(texto))
        if not opciones["aplicar"]:
            self.stdout.write("Simulación: no se guardó nada (usa --aplicar para guardar).")
