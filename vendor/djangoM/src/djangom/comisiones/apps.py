from django.apps import AppConfig, apps

MODULO = "comisiones"


def alcance_de_comisiones(usuario, qs):
    """Quien no administra ve solo las suyas. El ajuste se lee en cada consulta."""
    from djangom import permisos
    from djangom.conf import ajuste

    if not ajuste("COMISIONES_ALCANCE_POR_COMISIONISTA", True) or permisos.puede(usuario, f"{MODULO}.administrar"):
        return qs
    return qs.filter(comisionista=usuario)


class ComisionesConfig(AppConfig):
    name = "djangom.comisiones"
    label = "djangom_comisiones"
    verbose_name = "Comisiones"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from djangom import permisos
        from djangom.conf import ajuste
        from djangom.organizacion.activa import alcance_de_documento
        from djangom.pagos.senales import por_revertir

        from .servicios import al_revertir_pagos

        por_revertir.connect(al_revertir_pagos, dispatch_uid="djangom_comisiones_pago_revertido")
        permisos.registrar_modulo(MODULO, ajuste("COMISIONES_NOMBRE", "Comisiones"), url="djangom_comisiones:lista", modelos=self.get_models())
        permisos.registrar_alcance(self.get_model("Comision"), alcance_de_comisiones)
        permisos.registrar_restriccion(self.get_model("PeriodoComision"), alcance_de_documento)
        hay_cobros = apps.is_installed("djangom.pagos") and apps.is_installed("djangom.ventas")
        if hay_cobros and ajuste("COMISIONES_FUENTE_COBROS", True):
            from .fuente_cobros import registrar

            registrar()
