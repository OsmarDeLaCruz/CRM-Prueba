from django.apps import AppConfig, apps

# El módulo de djangom.permisos: «ventas.ver», «ventas.editar», «ventas.administrar».
MODULO = "ventas"


def alcance_por_vendedor(usuario, qs):
    """«Solo mis ventas»: con DJANGOM["VENTAS_ALCANCE_POR_VENDEDOR"] = True, quien no administra ventas ve solo las
    suyas (vendedor = él). Se lee en cada consulta: el ajuste no se congela al arrancar."""
    from djangom import permisos
    from djangom.conf import ajuste

    if not ajuste("VENTAS_ALCANCE_POR_VENDEDOR", False) or permisos.puede(usuario, "ventas.administrar"):
        return qs
    return qs.filter(vendedor=usuario)


def alcance_de_notas(usuario, qs):
    """Una nota se ve si se ve su venta."""
    from djangom import permisos

    from .models import Venta

    return qs.filter(venta__in=permisos.visibles(usuario, Venta))


def _seccion_del_contacto(request, contacto) -> dict:
    from django.db.models import Count, Q, Sum

    from djangom import permisos
    from djangom.organizacion.activa import de_organizacion
    from djangom.permisos import puede

    from .models import Estado, Venta

    qs = de_organizacion(permisos.visibles(request.user, Venta.objects.filter(cliente=contacto)))
    resumen = qs.aggregate(
        total=Sum("total", filter=Q(estado__in=Estado.vendidas(), moneda="MXN")),
        abiertas=Count("pk", filter=Q(estado__in=Estado.abiertas())),
    )
    return {
        "ventas": qs.select_related("vendedor").order_by("-fecha", "-pk")[:10],
        "ventas_cuantas": qs.count(),
        "ventas_resumen": resumen,
        "puede_vender": puede(request.user, "ventas.editar") and contacto.activo and contacto.es_cliente,
    }


class VentasConfig(AppConfig):
    name = "djangom.ventas"
    label = "djangom_ventas"
    verbose_name = "Ventas"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from djangom import permisos
        from djangom.conf import ajuste
        from djangom.contactos.secciones import registrar_seccion
        from djangom.organizacion.verificacion import exigir_app

        exigir_app()
        # Módulo «ventas»: ver (listado, detalle, PDF), editar (capturar, enviar, aceptar, entregar, cancelar, correo)
        # y administrar (ver todas aunque esté encendido el alcance por vendedor; emitir y cancelar notas de crédito,
        # que dejan dinero por devolver y van con quien responde por él, como las devoluciones de pagos).
        permisos.registrar_modulo(MODULO, ajuste("VENTAS_NOMBRE", "Ventas"), url="djangom_ventas:listado", modelos=self.get_models())
        permisos.registrar_alcance(self.get_model("Venta"), alcance_por_vendedor)
        permisos.registrar_alcance(self.get_model("NotaCredito"), alcance_de_notas)
        if apps.is_installed("djangom.inventario"):
            from djangom.inventario.servicios import registrar_documento

            from .inventario import aviso

            registrar_documento(self.get_model("Venta"), aviso)
        registrar_seccion(
            "Ventas", "djangom/ventas/del_contacto.html", clave="ventas", permiso="ventas.ver", orden=10,
            contexto=_seccion_del_contacto,
        )  # fmt: skip
