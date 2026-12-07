from django.apps import AppConfig

MODULO = "embudo"


def alcance_por_responsable(usuario, qs):
    """«Solo mis oportunidades»: con DJANGOM["EMBUDO_ALCANCE_POR_RESPONSABLE"] = True, quien no administra el embudo
    ve solo las suyas (responsable = él). Se lee en cada consulta: el ajuste no se congela al arrancar."""
    from djangom import permisos
    from djangom.conf import ajuste

    if not ajuste("EMBUDO_ALCANCE_POR_RESPONSABLE", False) or permisos.puede(usuario, "embudo.administrar"):
        return qs
    return qs.filter(responsable=usuario)


def _del_contacto(request, contacto) -> dict:
    """Contexto de la sección «Oportunidades» del detalle del contacto: las suyas y el alta en un <dialog>."""
    from .vistas import contexto_del_contacto

    return contexto_del_contacto(request, contacto)


class EmbudoConfig(AppConfig):
    name = "djangom.embudo"
    label = "djangom_embudo"
    verbose_name = "Embudo de ventas"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from djangom import permisos
        from djangom.conf import ajuste

        # Módulo «embudo»: ver (tablero, lista, detalle, indicadores, exportar), editar (alta, cambios, mover, ganar,
        # perder, reabrir) y administrar (importar, y ver todas aunque esté encendido el alcance por responsable).
        permisos.registrar_modulo(MODULO, ajuste("EMBUDO_NOMBRE", "Oportunidades"), url="djangom_embudo:tablero", modelos=self.get_models())
        permisos.registrar_alcance(self.get_model("Oportunidad"), alcance_por_responsable)
        if ajuste("EMBUDO_SECCION_CONTACTO", True):
            from djangom.contactos.secciones import registrar_seccion

            registrar_seccion(
                ajuste("EMBUDO_NOMBRE", "Oportunidades"), "djangom/embudo/del_contacto.html", clave="oportunidades",
                orden=20, permiso="embudo.ver", contexto=_del_contacto,
            )  # fmt: skip
