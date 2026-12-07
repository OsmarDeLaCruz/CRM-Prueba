"""djangom.organizacion.clave_con_alcance: la caché de lo que cada quien ve nunca se comparte entre organizaciones.

T2-18, cimejal e59b72d: la lista de gestoras se guardaba bajo una llave global, y la primera cuenta que la calculaba
dejaba sus nombres a la vista de las otras organizaciones.
"""

from django.contrib.auth.models import AnonymousUser
from django.core.cache import cache

from djangom import contexto, permisos
from djangom.organizacion import clave_con_alcance
from djangom.organizacion.models import Membresia
from djangom.ventas.models import Venta

from .organizacion_base import DosOrganizaciones


class ClaveConAlcanceTests(DosOrganizaciones):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.addCleanup(cache.clear)

    def folios(self, usuario):
        def calcular():
            return sorted(permisos.visibles(usuario, Venta).values_list("folio", flat=True))

        return cache.get_or_set(clave_con_alcance(usuario, "folios", 1), calcular)

    def test_lo_que_guarda_una_organizacion_no_lo_lee_otra(self):
        de_a, de_b = self.pedido_en(self.a), self.pedido_en(self.b)
        self.assertEqual(self.folios(self.uno), [de_a.folio])
        self.assertEqual(self.folios(self.dos), [de_b.folio])
        self.assertEqual(self.folios(self.ambos), sorted([de_a.folio, de_b.folio]))
        self.assertEqual(self.folios(self.ajeno), [])

    def test_la_llave_cambia_con_el_alcance(self):
        claves = {
            clave_con_alcance(u, "folios", 1)
            for u in (self.uno, self.dos, self.ambos, self.ajeno, self._jefa(), AnonymousUser(), None)
        }
        self.assertEqual(len(claves), 6)  # AnonymousUser y None son el mismo alcance: ninguno
        self.assertNotEqual(clave_con_alcance(self.uno, "folios", 1), clave_con_alcance(self.uno, "folios", 2))
        self.assertNotEqual(clave_con_alcance(self.uno, "folios", 1), clave_con_alcance(self.uno, "otra", 1))
        with contexto.usar(organizacion=self.a.pk):
            en_a = clave_con_alcance(self.ambos, "folios", 1)
        with contexto.usar(organizacion=self.b.pk):
            en_b = clave_con_alcance(self.ambos, "folios", 1)
        self.assertNotEqual(en_a, en_b)
        self.assertNotIn(en_a, claves)

    def test_mismo_rol_y_membresias_comparten_llave_solo_si_se_pide(self):
        self.assertEqual(clave_con_alcance(self.uno, "folios"), clave_con_alcance(self.uno, "folios", 0))
        otro = self.usuario("sin_cache", "operador")
        self.assertEqual(
            clave_con_alcance(otro, "folios", por_persona=False),
            clave_con_alcance(self.ajeno, "folios", por_persona=False),
        )
        Membresia.objects.create(usuario=otro, organizacion=self.a)
        self.assertEqual(
            clave_con_alcance(otro, "folios", por_persona=False),
            clave_con_alcance(self.uno, "folios", por_persona=False),
        )
        self.assertNotEqual(clave_con_alcance(otro, "folios"), clave_con_alcance(self.uno, "folios"))

    def test_mismo_rol_con_alcance_propio_no_se_leen(self):
        """Auditoría 2b: dos cuentas del mismo rol y membresías con «solo lo mío» compartían la llave por defecto."""
        otra = self.usuario("misma_org", "operador")
        Membresia.objects.create(usuario=otra, organizacion=self.a)

        def mios(usuario):
            return cache.get_or_set(clave_con_alcance(usuario, "mios", 1), lambda: [usuario.username])

        self.assertEqual(mios(self.uno), [self.uno.username])
        self.assertEqual(mios(otra), ["misma_org"])
