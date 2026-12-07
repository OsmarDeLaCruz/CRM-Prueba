from django.apps import AppConfig

# El módulo de djangom.permisos: «pos.ver», «pos.editar» (abrir y cerrar turno, cobrar, mover efectivo) y
# «pos.administrar» (cajas, cancelar, devolver, marcar facturadas).
MODULO = "pos"


class PosConfig(AppConfig):
    name = "djangom.pos"
    label = "djangom_pos"
    verbose_name = "Punto de venta"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from djangom import permisos
        from djangom.conf import ajuste
        from djangom.organizacion.verificacion import exigir_app

        exigir_app()
        permisos.registrar_modulo(MODULO, ajuste("POS_NOMBRE", "Punto de venta"), url="djangom_pos:turnos", modelos=self.get_models())
