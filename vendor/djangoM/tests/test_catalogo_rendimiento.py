"""djangom.catalogo: ajuste masivo de precios en lote e índice para el orden por código.

Banco de carga 2026-10-31 (5 mil productos): aplicar_ajuste hacía un UPDATE y un INSERT de bitácora por producto, y
`ordering = ["codigo"]` no tenía índice que lo sirviera (solo la restricción única sobre Lower("codigo")).
"""

from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext

from djangom.auditoria import Registro, historial
from djangom.catalogo import servicios
from djangom.catalogo.models import Categoria, Producto


class AjusteEnLoteTest(TestCase):
    def aplicar(self, n: int) -> int:
        categoria = Categoria.objects.create(nombre=f"Cat {n}")
        for i in range(n):
            Producto.objects.create(codigo=f"P{n}-{i:03}", nombre=f"P {i}", categoria=categoria, precio=Decimal("10"))
        with CaptureQueriesContext(connection) as capturadas:
            servicios.aplicar_ajuste(categoria, "10", "centavos", self.usuario)
        return len(capturadas)

    def setUp(self):
        self.usuario = get_user_model().objects.create_user("jefe")

    def test_consultas_fijas_y_mismo_resultado(self):
        self.aplicar(1)  # la primera vez también lee el ContentType, que queda en caché
        self.assertEqual(self.aplicar(4), self.aplicar(12))
        self.assertEqual(set(Producto.objects.values_list("precio", flat=True)), {Decimal("11.00")})
        producto = Producto.objects.get(codigo="P4-000")
        r = historial(producto).get()
        self.assertEqual(
            (r.cambios, r.origen, r.usuario), ({"precio": ["10.0000", "11.00"]}, "ajuste_masivo", self.usuario)
        )
        self.assertEqual(Registro.objects.filter(origen="ajuste_masivo").count(), 17)

    def test_el_orden_por_codigo_tiene_indice(self):
        indices = {i.name: i.fields for i in Producto._meta.indexes}
        self.assertEqual(indices["dm_catalogo_codigo_orden"], ["codigo"])
