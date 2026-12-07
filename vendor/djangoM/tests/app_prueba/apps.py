from django.apps import AppConfig


class AppPruebaConfig(AppConfig):
    """Modelos mínimos para probar los módulos que tocan el ORM; solo existe en la suite."""

    name = "tests.app_prueba"
    label = "app_prueba"

    def ready(self):
        from djangom import permisos

        # La hoja y los tableros de las pruebas (tests/hoja_urls.py, tests/tablero_urls.py) ganan acciones con estos
        # permisos; el catálogo de cualquier prueba los consulta, así que el módulo existe siempre, como en un CRM.
        permisos.registrar_modulo("cuentas", "Cuentas")
        permisos.registrar_modulo("encargos", "Encargos")
