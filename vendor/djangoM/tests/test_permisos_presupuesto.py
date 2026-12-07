"""djangom.permisos.pruebas.presupuesto_de_consultas: el tope de consultas de una página no depende de los settings de
caché ni del orden de las pruebas.

T3-10 de la auditoría de CRM (2026-11-08): cimejal 4ab13b4 midió la cota de /analitica/ con la caché caliente y tuvo
que limpiarla en cada setUp; fina eef2cf2 tuvo que subir todos sus topes en uno cuando djangoM cambió cuándo se
enciende la caché de permisos.
"""

from django.test import override_settings

from djangom.permisos.pruebas import presupuesto_de_consultas
from tests.test_permisos import CACHE_COMPARTIDA, Base, pantallas


@pantallas
@override_settings(CACHES=CACHE_COMPARTIDA, DJANGOM={"PERMISOS_CACHE": True})
class PresupuestoTests(Base):
    def contar(self, **opciones):
        with presupuesto_de_consultas(self, 100, **opciones) as consultas:
            self.assertEqual(self.client.get("/fichas/").status_code, 200)
        return len(consultas)

    def test_la_cifra_no_depende_de_si_la_cache_ya_estaba_caliente(self):
        self.client.force_login(self.consulta)
        primera, segunda = self.contar(), self.contar()
        self.assertEqual(primera, segunda)
        # Sin el helper, la caché del proyecto (encendida aquí) ya está caliente y la cifra baja.
        with presupuesto_de_consultas(self, 100, cache_permisos=True):
            self.client.get("/fichas/")
        with override_settings(DJANGOM={"PERMISOS_CACHE": True}), self.assertNumQueries(primera - 1):
            self.client.get("/fichas/")

    def test_encendida_empieza_fria(self):
        self.client.force_login(self.consulta)
        apagada = self.contar()
        self.assertEqual(self.contar(cache_permisos=True), apagada)

    def test_pasarse_falla_con_la_lista_de_consultas(self):
        self.client.force_login(self.consulta)
        hechas = self.contar()
        with self.assertRaisesMessage(AssertionError, f"{hechas} consultas; el presupuesto es {hechas - 1}:\n1. "):
            with presupuesto_de_consultas(self, hechas - 1):
                self.client.get("/fichas/")
        with self.assertRaisesMessage(AssertionError, f"el presupuesto es exactamente {hechas + 1}"):
            with presupuesto_de_consultas(self, hechas + 1, exacto=True):
                self.client.get("/fichas/")
