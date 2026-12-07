from django.apps import AppConfig

MODULO = "gastos"


def alcance_de_gastos(usuario, qs):
    """Cada quien ve los suyos; quien aprueba, todos. Se lee en cada consulta: el rol puede cambiar."""
    from djangom import permisos

    if permisos.puede(usuario, f"{MODULO}.administrar"):
        return qs
    return qs.filter(hecho_por=usuario)


class GastosConfig(AppConfig):
    name = "djangom.gastos"
    label = "djangom_gastos"
    verbose_name = "Gastos"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from djangom import permisos, uuid_fiscal
        from djangom.conf import ajuste
        from djangom.pagos.senales import por_revertir

        from .models import Estado, Gasto
        from .servicios import al_revertir_pagos

        por_revertir.connect(al_revertir_pagos, dispatch_uid="djangom_gastos_reembolso_revertido")

        permisos.registrar_modulo(MODULO, ajuste("GASTOS_NOMBRE", "Gastos"), url="djangom_gastos:lista", modelos=self.get_models())
        permisos.registrar_alcance(Gasto, alcance_de_gastos)
        uuid_fiscal.registrar(
            MODULO, vivos=lambda: Gasto.objects.exclude(estado=Estado.CANCELADO), describir=lambda g: f"gastos ({g.folio})"
        )
