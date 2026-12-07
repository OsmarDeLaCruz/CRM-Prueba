from django.apps import AppConfig

from djangom.conf import ajuste

MODULO = "inventario"


def registrar_permisos() -> None:
    """Registra el módulo «inventario». Corre en ready() salvo con DJANGOM["INVENTARIO_PERMISOS"] = False; el proyecto
    puede llamarla desde su propio ready().

    ver: existencias, kardex, movimientos y conteos. editar: movimientos manuales, capturar un conteo e importar
    existencias iniciales. administrar: revertir movimientos, aplicar o cancelar un conteo y los almacenes; las tres
    cambian el valor del inventario o lo que ven los demás.
    """
    from djangom import permisos

    modelos = [f"djangom_inventario.{m}" for m in ("almacen", "movimiento", "existencia", "reserva", "conteo")]
    modelos.append("djangom_inventario.conteopartida")
    permisos.registrar_modulo(MODULO, "Inventario", url="djangom_inventario:existencias", modelos=modelos)


class InventarioConfig(AppConfig):
    name = "djangom.inventario"
    label = "djangom_inventario"
    verbose_name = "Inventario"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        if ajuste("INVENTARIO_PERMISOS", True):
            registrar_permisos()
