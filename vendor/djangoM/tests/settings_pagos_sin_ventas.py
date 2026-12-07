"""Un CRM con djangom.pagos y sin djangom.ventas (ni catálogo): su pedido propio va por la FK `Pago.venta` con
PAGOS_MODELO_VENTA (T2-01). Con migraciones reales: lo que se prueba es que el grafo se arma sin djangom_ventas."""

import os

from .settings import *  # noqa: F403

_FUERA = {"djangom.ventas", "djangom.catalogo", "djangom.inventario", "djangom.pos", "djangom.comisiones",
          "djangom.compras", "djangom.produccion", "djangom.portal", "djangom.proyectos", "djangom.gastos",
          "djangom.documentos", "tests.app_prueba"}  # fmt: skip
INSTALLED_APPS = [a for a in INSTALLED_APPS if a not in _FUERA] + ["tests.pagos_sin_ventas"]  # noqa: F405
# Con DJANGOM_PG, la misma Postgres que la suite (dinero con candados), en una base de prueba propia del proceso.
if os.environ.get("DJANGOM_PG"):
    _default = DATABASES["default"]  # noqa: F405
    DATABASES = {"default": {**_default, "TEST": {"NAME": f"test_{_default['NAME']}_sin_ventas_{os.getpid()}"}}}
else:
    DATABASES = {"default": {"ENGINE": "django.db.backends.sqlite3", "NAME": ":memory:"}}
DJANGOM = {**DJANGOM, "PAGOS_MODELO_VENTA": "pagos_sin_ventas.Pedido"}  # noqa: F405
ROOT_URLCONF = "tests.pagos_sin_ventas.urls"
