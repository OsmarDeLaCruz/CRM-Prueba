"""Base de las pruebas de djangom.pagos: la de ventas más roles de cobranza, un proveedor y pedidos con fecha controlada.
Sin pruebas propias.

Los montos dorados salen del producto «Libro» de tests/ventas_base.py: $50 sin IVA, así que N libros son N × 50 justos.
"""

from datetime import date, datetime, time

from django.test import override_settings
from django.utils import timezone

from djangom import permisos
from djangom.contactos import servicios as contactos
from djangom.permisos import registro
from djangom.ventas import servicios as ventas
from djangom.ventas.models import Venta

from .ventas_base import AJUSTES, FETCH, HTMX, D, partida  # noqa: F401 - las reexporta
from .ventas_base import Base as VentasBase

AJUSTES_PAGOS = {**AJUSTES, "PERIODO_ANIO_MIN": 2020}


def momento(dia: date) -> datetime:
    """El mediodía local de `dia`, con zona: lo que guarda `aceptada_el`."""
    return timezone.make_aware(datetime.combine(dia, time(12)))


@override_settings(ROOT_URLCONF="tests.pagos_urls", LOGIN_URL="/entrar/", DJANGOM=AJUSTES_PAGOS)
class Base(VentasBase):
    """Roles de la base de ventas más: lector (pagos.ver), cobrador (pagos.editar) y tesorero (pagos.administrar)."""

    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(registro.restaurar, registro.copia())
        lectura = {"ventas": "ver", "contactos": "ver"}
        permisos.registrar_rol("lector", "Lector", {**lectura, "pagos": "ver"})
        permisos.registrar_rol("cobrador", "Cobrador", {**lectura, "pagos": "editar"})
        permisos.registrar_rol("tesorero", "Tesorero", {**lectura, "pagos": "administrar"})
        super().setUpClass()

    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.lector = cls.usuario("lector", "lector")
        cls.cobrador = cls.usuario("cobrador", "cobrador", "Dora", "Cobranza")
        cls.tesorero = cls.usuario("tesorero", "tesorero", "Elsa", "Tesorería")
        cls.proveedor = contactos.crear(cls.gerente, {
            "tipo": "empresa", "nombre": "Proveedora Ejemplo", "es_cliente": False,
            "es_proveedor": True,
        })  # fmt: skip
        cls.otro_cliente = contactos.crear(cls.gerente, {"tipo": "persona", "nombre": "Cliente Dos"})

    def pedido_de(
        self, libros, aceptado: date | None = None, dias_credito=0, cliente=None, precio=None, **datos
    ) -> Venta:
        """Un pedido de `libros` × $50 aceptado el día `aceptado` (hoy si no se da), con sus días de crédito."""
        datos.setdefault("cliente", cliente or self.cliente)
        if dias_credito:
            datos.update(condicion="credito", dias_credito=dias_credito)
        venta = ventas.aceptar(
            ventas.guardar_borrador(None, self.vendedor, datos, [partida(self.libro, str(libros), precio)]),
            self.vendedor,
        )
        if aceptado is not None:
            Venta.objects.filter(pk=venta.pk).update(aceptada_el=momento(aceptado))
            venta.refresh_from_db()
        return venta
