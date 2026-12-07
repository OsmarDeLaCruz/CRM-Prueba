"""Comprobaciones compartidas de la búsqueda por columnas ya normalizadas (djangom.texto.CampoBusqueda).

Banco de carga 2026-10-31: buscar recalculaba el texto sin acentos en cada fila (53 REPLACE en SQLite, TRANSLATE en
Postgres) y unía relaciones a muchos con JOIN + DISTINCT. Cada módulo pasó a su columna propia más la del contacto o el
producto por FK; estas ayudas comparan contra los campos sueltos de antes y revisan el SQL.
"""

from djangom.texto import buscar


class BusquedaNormalizada:
    """Mezcla para un TestCase."""

    def assertMismosResultados(self, qs, antes, ahora, consultas):
        """Cada consulta encuentra lo mismo con los campos de antes que con las columnas de ahora (y algo)."""
        for consulta in consultas:
            with self.subTest(consulta=consulta):
                viejo = list(buscar(qs, consulta, antes).order_by("pk").values_list("pk", flat=True))
                nuevo = list(buscar(qs, consulta, ahora).order_by("pk").values_list("pk", flat=True))
                self.assertEqual(nuevo, viejo)

    def assertSinCalculoPorFila(self, qs):
        """Ni DISTINCT ni el texto sin acentos armado en la consulta: la columna ya lo trae."""
        sql = str(qs.query).upper()
        self.assertNotIn("DISTINCT", sql)
        self.assertNotIn("REPLACE(", sql)
        self.assertNotIn("TRANSLATE(", sql)
        self.assertIn("LIKE", sql)
