"""Borrador que queda al salir de «Nueva cotización» sin guardar: lo crea el autoguardado o la salida de la pantalla, y al
volver a «Nueva cotización» se ofrece continuarlo o eliminarlo (2026-11-12)."""

from djangom.embudo.models import Oportunidad
from djangom.ventas.models import Venta

from comercial import servicios as s
from comercial.models import Cotizacion, EstadoCotizacion

from . import test_vistas_cotizaciones as base


class BorradorPendiente(base.Editor):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.vendedor)

    def autoguardar(self, **extra):
        return self.client.post(self.url("cotizacion_nueva"), self.datos(autoguardado="1", **extra),
                                headers={"X-Requested-With": "XMLHttpRequest", "Accept": "application/json"})

    def test_el_autoguardado_deja_un_borrador_de_quien_lo_escribio(self):
        r = self.autoguardar()
        self.assertEqual(r.status_code, 200)
        cot = Cotizacion.objects.get()
        self.assertEqual((cot.estado, cot.autoguardada_por_id), (EstadoCotizacion.BORRADOR, self.vendedor.pk))

    def test_la_salida_de_la_pantalla_guarda_sin_dejar_avisos_en_la_sesion(self):
        r = self.client.post(self.url("cotizacion_nueva"), self.datos(autoguardado="1", salida="1"))
        self.assertEqual(r.json()["ok"], True)
        cot = Cotizacion.objects.get()
        self.assertEqual(cot.autoguardada_por_id, self.vendedor.pk)
        self.assertEqual(list(r.wsgi_request._messages), [])

    def test_sin_corregir_lo_marcado_no_se_guarda_ningun_borrador(self):
        r = self.client.post(self.url("cotizacion_nueva"), self.datos(autoguardado="1", salida="1", cliente=""))
        self.assertEqual(r.status_code, 422)
        self.assertFalse(Cotizacion.objects.exists())

    def test_al_abrir_nueva_cotizacion_ofrece_continuar_o_eliminar(self):
        self.autoguardar()
        cot = Cotizacion.objects.get()
        r = self.client.get(self.url("cotizacion_nueva"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Cotización guardada como borrador")
        self.assertContains(r, cot.folio)
        self.assertContains(r, f'href="{self.url("cotizacion_editar", cot.pk)}"')
        self.assertContains(r, f'action="{self.url("cotizacion_borrador_eliminar", cot.pk)}"')
        self.assertContains(r, "Continuar")
        self.assertContains(r, "Eliminar")
        self.assertNotContains(r, "data-co-cotizacion")

    def test_sin_borradores_pendientes_abre_el_editor_en_blanco(self):
        self.assertContains(self.client.get(self.url("cotizacion_nueva")), "data-co-cotizacion")

    def test_guardar_la_cotizacion_quita_el_aviso(self):
        self.autoguardar()
        cot = Cotizacion.objects.get()
        datos = self.datos(**{"partidas-INITIAL_FORMS": "0", "cotizacion": cot.pk})
        self.client.post(self.url("cotizacion_editar", cot.pk), datos)
        cot.refresh_from_db()
        self.assertIsNone(cot.autoguardada_por_id)
        self.assertContains(self.client.get(self.url("cotizacion_nueva")), "data-co-cotizacion")

    def test_eliminar_borra_el_borrador_y_su_venta_sin_dejar_oportunidad(self):
        self.autoguardar()
        cot = Cotizacion.objects.get()
        self.assertEqual(Oportunidad.objects.count(), 0, "el autoguardado no abre oportunidad (test_revision_pr2)")
        r = self.client.post(self.url("cotizacion_borrador_eliminar", cot.pk), {"next": self.url("cotizacion_nueva")})
        self.assertEqual(r.status_code, 302)
        self.assertFalse(Cotizacion.objects.exists())
        self.assertFalse(Venta.objects.exists())
        self.assertEqual(Oportunidad.objects.count(), 0)
        self.assertContains(self.client.get(self.url("cotizacion_nueva")), "data-co-cotizacion")

    def test_solo_se_elimina_un_borrador_que_quedo_sin_guardar(self):
        guardada = s.guardar_cotizacion(None, self.vendedor, razon_social=self.coe, datos={
            "cliente": self.cliente, "vendedor": self.vendedor, "lugar_entrega": "LAB"},
            partidas=[{"producto": self.bomba, "cantidad": 1}])  # fmt: skip
        self.client.post(self.url("cotizacion_borrador_eliminar", guardada.pk))
        self.assertTrue(Cotizacion.objects.filter(pk=guardada.pk).exists(), "guardada con el botón: no se borra por aquí")
        Cotizacion.objects.filter(pk=guardada.pk).update(autoguardada_por=self.vendedor)
        s.cambiar_estado(guardada, self.vendedor, EstadoCotizacion.ENVIADA)
        self.client.post(self.url("cotizacion_borrador_eliminar", guardada.pk))
        self.assertTrue(Cotizacion.objects.filter(pk=guardada.pk).exists(), "enviada: no es borrador")

    def test_no_se_elimina_el_borrador_de_otro_vendedor(self):
        self.autoguardar()
        cot = Cotizacion.objects.get()
        self.client.force_login(self.otro)
        r = self.client.post(self.url("cotizacion_borrador_eliminar", cot.pk))
        self.assertEqual(r.status_code, 404)
        self.assertTrue(Cotizacion.objects.filter(pk=cot.pk).exists())

    def test_el_editor_manda_al_salir_y_el_aviso_se_ve(self):
        pantalla = self.client.get(self.url("cotizacion_nueva"))
        self.assertContains(pantalla, "autoguardado.js")
