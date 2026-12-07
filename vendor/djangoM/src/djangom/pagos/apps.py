from django.apps import AppConfig

MODULO = "pagos"


def _seccion_de_la_venta(request, venta) -> dict:
    from djangom import permisos

    from . import saldos
    from .models import Pago

    if venta.aceptada_el is None and not venta.pagos.exists():
        return {"sin_cobros": True}
    estado = saldos.estado_de(venta)
    filas = Pago.objects.filter(venta=venta).select_related("revierte", "reverso").order_by("fecha", "pk")
    return {
        "estado": estado,
        "pagos": filas,
        "puede_cobrar": permisos.puede(request.user, "pagos.editar") and estado.saldo > 0,
    }


def _con_cuenta(request, contacto) -> bool:
    """La pestaña «Cuenta» para un cliente, un proveedor o quien ya tenga pagos; sin eso no tendría nada que mostrar."""
    return contacto.es_cliente or contacto.es_proveedor or contacto.pagos.exists()


def _seccion_del_contacto(request, contacto) -> dict:
    from djangom import permisos
    from djangom.organizacion.activa import de_organizacion

    from . import saldos
    from .models import Direccion, Pago

    cuentas = saldos.cuentas_de(contacto, usuario=request.user)
    ultimos = de_organizacion(permisos.visibles(request.user, Pago.objects.filter(contacto=contacto)))
    ultimos = ultimos.select_related("revierte")
    ultimos = ultimos.order_by("-fecha", "-pk")[:8]
    return {
        "cuentas": cuentas,
        "ultimos": ultimos,
        "anticipos": saldos.anticipos_con_disponible(contacto, Direccion.COBRO, usuario=request.user),
        "puede_cobrar": permisos.puede(request.user, "pagos.editar") and contacto.activo,
        "puede_pagar": permisos.puede(request.user, "pagos.administrar") and contacto.activo and contacto.es_proveedor,
        "puede_devolver": permisos.puede(request.user, "pagos.administrar"),
    }


def _con_saldo(request, qs):
    """Las ventas que hoy tienen algo por cobrar (saldo positivo). Una subconsulta y no `pk__in` con la lista de pks:
    con miles de pedidos la lista rebasaba el tope de parámetros de la base (banco de carga 2026-10-31)."""
    from . import saldos
    from .fuentes import fuentes

    fuente = next((f for f in fuentes("cobro") if f.modelo is qs.model), None)
    if fuente is None:
        return qs.none()
    con_saldo = saldos.Pendientes("cobro", positivos=True, filtrar=lambda f, q: q.filter(pk__in=qs.values("pk")))
    if con_saldo.en_python:
        return qs.filter(pk__in=[p.documento.pk for p in con_saldo if p.fuente is fuente])
    return qs.filter(pk__in=con_saldo.consulta(fuente).values("pk"))


def _revisar_destino(app_configs=None, **kwargs):
    """djangom.ventas lee `venta.pagos` y su acumulado: con ventas instalado, la FK `Pago.venta` tiene que ser suya."""
    from django.apps import apps
    from django.core import checks

    from .destino import VENTAS, con_ventas, modelo_venta

    if apps.is_installed("djangom.ventas") and not con_ventas():
        return [
            checks.Error(
                f"DJANGOM['PAGOS_MODELO_VENTA'] es {modelo_venta()!r} y djangom.ventas está instalado.",
                hint=f"Con djangom.ventas, PAGOS_MODELO_VENTA tiene que ser {VENTAS!r} (o no fijarse).",
                id="djangom_pagos.E001",
            )
        ]
    return []


def _revisar_documentos(app_configs=None, **kwargs):
    """El recibo y el estado de cuenta en PDF incluyen djangom/documentos/_emisor_pdf.html (MaxiFum, 2026-11-15)."""
    from django.apps import apps
    from django.core import checks

    if apps.is_installed("djangom.documentos"):
        return []
    return [
        checks.Warning(
            "djangom.pagos sin djangom.documentos en INSTALLED_APPS: el recibo y el estado de cuenta en PDF fallan "
            "(no encuentran djangom/documentos/_emisor_pdf.html).",
            hint='Agrega "djangom.documentos" a INSTALLED_APPS.',
            id="djangom_pagos.W001",
        )
    ]


def _revisar_fuentes(app_configs=None, **kwargs):
    """Una `Fuente.acreditaciones` sin `usuario=` no puede dejar fuera las notas de documentos que el usuario no ve: el
    estado de cuenta con usuario falla cerrada (saldos._acreditaciones). Consejo del 2026-11-16 sobre 0.13.0."""
    from django.core import checks

    from .fuentes import fuentes
    from .saldos import _acepta_usuario

    return [
        checks.Error(
            f"La fuente de pagos de {f.modelo._meta.label} tiene `acreditaciones` sin el parámetro `usuario=`: el "
            "estado de cuenta de una pantalla falla en vez de listar notas de documentos que el usuario no ve.",
            hint="Agrega `usuario=None` a la función y deja fuera lo de los documentos que `permisos.visibles` no da.",
            id="djangom_pagos.E002",
        )
        for f in fuentes()
        if f.acreditaciones is not None and not _acepta_usuario(f.acreditaciones)
    ]


class PagosConfig(AppConfig):
    name = "djangom.pagos"
    label = "djangom_pagos"
    verbose_name = "Pagos"
    default_auto_field = "django.db.models.BigAutoField"

    def ready(self):
        from django.apps import apps
        from django.core import checks
        from django.db.models.signals import post_save

        from djangom import permisos
        from djangom.conf import ajuste
        from djangom.contactos.secciones import registrar_seccion as seccion_contacto
        from djangom.organizacion.verificacion import exigir_app

        from .destino import con_ventas
        from .models import Pago, recalcular_acumulados

        exigir_app()
        checks.register(_revisar_destino)
        checks.register(_revisar_documentos)
        checks.register(_revisar_fuentes)

        # loaddata guarda con raw=True y no pasa por Pago.save: sin esto, una restauración desde fixtures dejaba los pagos
        # sin su AcumuladoVenta y la bandeja los mostraba sin cobrar (consejo del 2026-10-31).
        def _acumulado_tras_fixture(sender, instance, raw=False, using=None, **kwargs):
            if raw and instance.venta_id is not None:
                recalcular_acumulados({instance.venta_id}, using=using or "default")

        # weak=False: es una función local de ready() y, con la referencia débil de fábrica, se recogía al salir.
        post_save.connect(
            _acumulado_tras_fixture, sender=Pago, weak=False, dispatch_uid="djangom_pagos_acumulado_fixture"
        )

        # Módulo «pagos»: ver (bandeja, recibos, antigüedad, estados de cuenta), editar (cobrar y aplicar anticipos) y
        # administrar (pagos a proveedores, devoluciones y reversos).
        permisos.registrar_modulo(MODULO, ajuste("PAGOS_NOMBRE", "Cobranza"), url="djangom_pagos:bandeja",
                                  modelos=[self.get_model("Pago")])  # fmt: skip
        # Un pago se ve si se ve su contacto: con «solo mis contactos», el id de un cobro ajeno no sirve. La venta no
        # entra: el estado de cuenta de un contacto visible muestra los cobros de todas sus ventas y deja revertirlos.
        permisos.heredar_alcance(self.get_model("Pago"), "contacto")
        if apps.is_installed("djangom.ventas") and con_ventas():
            from djangom.ventas.secciones import registrar_filtro, registrar_seccion

            from .fuentes import fuente_ventas, registrar_fuente

            registrar_fuente(fuente_ventas())
            registrar_seccion(
                "Cobros", "djangom/pagos/de_la_venta.html", clave="cobros", permiso="pagos.ver", orden=10,
                contexto=_seccion_de_la_venta,
            )  # fmt: skip
            registrar_filtro("con_saldo", "Con saldo por cobrar", _con_saldo, permiso="pagos.ver")
        seccion_contacto(
            "Cuenta", "djangom/pagos/del_contacto.html", clave="cuenta", permiso="pagos.ver", orden=20,
            contexto=_seccion_del_contacto,
            condicion=_con_cuenta,
        )  # fmt: skip
