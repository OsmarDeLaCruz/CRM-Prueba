from django.apps import AppConfig, apps


def alcance_por_comprador(usuario, qs):
    """«Solo mis compras»: con DJANGOM["COMPRAS_ALCANCE_POR_COMPRADOR"] = True, quien no administra compras ve solo
    las órdenes que compra él. Se lee en cada consulta: el ajuste no se congela al arrancar."""
    from djangom import permisos
    from djangom.conf import ajuste

    if not ajuste("COMPRAS_ALCANCE_POR_COMPRADOR", False) or permisos.puede(usuario, "compras.administrar"):
        return qs
    return qs.filter(comprador=usuario)


def _con_compras(request, contacto) -> bool:
    """La pestaña «Compras» solo para un proveedor o un contacto que ya tenga órdenes o facturas de proveedor."""
    return contacto.es_proveedor or contacto.ordenes_compra.exists() or contacto.facturas_proveedor.exists()


def _seccion_del_contacto(request, contacto) -> dict:
    from django.db.models import Count, Q

    from djangom import permisos
    from djangom.organizacion.activa import de_organizacion

    from .models import Estado, EstadoFactura, FacturaProveedor, OrdenCompra

    qs = de_organizacion(permisos.visibles(request.user, OrdenCompra.objects.filter(proveedor=contacto)))
    facturas = FacturaProveedor.objects.filter(proveedor=contacto).exclude(estado=EstadoFactura.CANCELADA)
    facturas = de_organizacion(permisos.visibles(request.user, facturas))
    return {
        "ordenes": qs.select_related("comprador").order_by("-fecha", "-pk")[:8],
        "ordenes_cuantas": qs.count(),
        "ordenes_resumen": qs.aggregate(abiertas=Count("pk", filter=Q(estado__in=Estado.abiertas()))),
        "facturas": facturas.order_by("vencimiento", "pk")[:8],
        "puede_comprar": permisos.puede(request.user, "compras.editar") and contacto.activo and contacto.es_proveedor,
    }


class ComprasConfig(AppConfig):
    name = "djangom.compras"
    label = "djangom_compras"
    verbose_name = "Compras"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from django.db.models.signals import post_save

        from djangom import permisos, uuid_fiscal
        from djangom.conf import ajuste
        from djangom.contactos.secciones import registrar_seccion
        from djangom.organizacion.verificacion import exigir_app
        from djangom.pagos.fuentes import registrar_fuente
        from djangom.pagos.models import Pago

        from .facturas import al_registrar_pago, fuente
        from .models import EstadoFactura, FacturaProveedor

        exigir_app()
        # Módulo «compras»: ver (órdenes, facturas, PDF), editar (capturar, enviar, recibir, registrar facturas,
        # cancelar, correo) y administrar (ver todas aunque esté encendido el alcance por comprador). Pagar una
        # factura pide además «pagos.administrar»: sacar dinero es de quien responde por la caja (djangom.pagos).
        permisos.registrar_modulo("compras", ajuste("COMPRAS_NOMBRE", "Compras"), url="djangom_compras:listado",
                                  modelos=self.get_models())  # fmt: skip
        permisos.registrar_alcance(self.get_model("OrdenCompra"), alcance_por_comprador)
        registrar_fuente(fuente())
        uuid_fiscal.registrar(
            "compras", vivos=lambda: FacturaProveedor.objects.exclude(estado=EstadoFactura.CANCELADA),
            describir=lambda f: f"compras ({f.titulo})",
        )  # fmt: skip
        if apps.is_installed("djangom.inventario"):
            from djangom.inventario.servicios import registrar_documento

            from .inventario import aviso

            registrar_documento(self.get_model("OrdenCompra"), aviso)
        post_save.connect(al_registrar_pago, sender=Pago, dispatch_uid="djangom_compras_estado_factura")
        registrar_seccion(
            "Compras", "djangom/compras/del_contacto.html", clave="compras", permiso="compras.ver", orden=15,
            contexto=_seccion_del_contacto,
            condicion=_con_compras,
        )  # fmt: skip
