from djangom.importar import ImportarCommand
from tests.app_prueba.importaciones import ImportarRegistros


class Command(ImportarCommand):
    importacion = ImportarRegistros
