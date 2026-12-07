from django.apps import AppConfig

MODULO = "produccion"


def alcance_por_responsable(usuario, qs):
    """«Solo mis órdenes»: con DJANGOM["PRODUCCION_ALCANCE_POR_RESPONSABLE"] = True, quien no administra ve las suyas."""
    from djangom import permisos
    from djangom.conf import ajuste

    if not ajuste("PRODUCCION_ALCANCE_POR_RESPONSABLE", False) or permisos.puede(usuario, f"{MODULO}.administrar"):
        return qs
    return qs.filter(responsable=usuario)


def _de_la_venta(request, venta) -> dict:
    from djangom import permisos
    from djangom.organizacion.activa import de_organizacion

    from .models import OrdenProduccion

    qs = OrdenProduccion.objects.filter(venta=venta).select_related("producto", "etapa")
    return {"ordenes": de_organizacion(permisos.visibles(request.user, qs)).order_by("-fecha", "-pk")}


class ProduccionConfig(AppConfig):
    name = "djangom.produccion"
    label = "djangom_produccion"
    verbose_name = "Producción"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from djangom import permisos
        from djangom.conf import ajuste
        from djangom.inventario.servicios import registrar_documento
        from djangom.organizacion.verificacion import exigir_app

        from .servicios import aviso_de_movimiento

        exigir_app()
        nombre = ajuste("PRODUCCION_NOMBRE", "Producción")
        permisos.registrar_modulo(MODULO, nombre, url="djangom_produccion:lista", modelos=self.get_models())
        permisos.registrar_alcance(self.get_model("OrdenProduccion"), alcance_por_responsable)
        registrar_documento(self.get_model("OrdenProduccion"), aviso_de_movimiento)
        if ajuste("PRODUCCION_SECCION_VENTA", True):
            from djangom.ventas.secciones import registrar_seccion

            registrar_seccion(
                nombre, "djangom/produccion/de_la_venta.html", clave="produccion", orden=40,
                permiso=f"{MODULO}.ver", contexto=_de_la_venta,
            )  # fmt: skip
