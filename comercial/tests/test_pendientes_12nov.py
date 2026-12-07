"""Pendientes del 12 de noviembre: cliente sin RFC, marca automática, OC fuera de la cotización, unidad de medida y que
toda cotización guardada se vea en el CRM."""

from decimal import Decimal as D

from django.urls import reverse
from djangom.contactos.models import Contacto
from djangom.embudo.models import Oportunidad

from almacen.models import FichaProducto, Marca
from comercial import servicios as s
from comercial.models import Cotizacion, UnidadMedida

from . import test_vistas_cotizaciones as base
from .test_vistas_cotizaciones import Pantallas


class ClienteSinRfc(Pantallas):
    def test_alta_rapida_sin_rfc(self):
        self.client.force_login(self.vendedor)
        r = self.client.post(reverse("catalogos:cliente_rapido"), {"nombre": "Prospecto SA", "correo": "p@prospecto.mx",
                                                                    "telefono": "33 1234 5678"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(Contacto.objects.get(nombre="Prospecto SA").rfc, "")

    def test_se_cotiza_a_un_cliente_sin_rfc(self):
        prospecto = Contacto.objects.create(nombre="Prospecto SA", es_cliente=True)
        cot = s.guardar_cotizacion(None, self.vendedor, razon_social=self.coe, datos={
            "cliente": prospecto, "vendedor": self.vendedor, "lugar_entrega": "LAB"},
            partidas=[{"producto": self.bomba, "cantidad": 1}])  # fmt: skip
        self.assertEqual(cot.venta.cliente.rfc, "")
        self.assertTrue(Oportunidad.objects.filter(contacto=prospecto).exists())


class PendientesDelEditor(base.Editor):
    def test_la_oc_no_se_pide_al_cotizar_sino_al_aceptar(self):
        self.client.force_login(self.vendedor)
        r = self.client.get(self.url("cotizacion_nueva"))
        self.assertNotContains(r, "oc_cliente")
        self.assertNotContains(r, "OC del cliente")
        self.client.post(self.url("cotizacion_nueva"), self.datos())
        cot = Cotizacion.objects.get()
        self.assertEqual(cot.oc_cliente, "")
        self.assertNotContains(self.client.get(self.url("cotizacion_detalle", cot.pk)), "OC del cliente")
        # Al aceptar la venta sí se captura (ver test_vistas_cotizaciones: convertir sin OC es un error).
        r = self.client.post(self.url("cotizacion_convertir", cot.pk), {"oc_cliente": ""})
        self.assertNotEqual(r.status_code, 302)

    def test_la_marca_se_ofrece_de_las_registradas_y_el_producto_trae_la_suya(self):
        marca = Marca.objects.create(nombre="Goulds")
        FichaProducto.objects.update_or_create(producto=self.bomba, defaults={"marca": marca})
        self.client.force_login(self.vendedor)
        r = self.client.get(self.url("cotizacion_nueva"))
        self.assertContains(r, '<datalist id="co-marcas">')
        self.assertContains(r, '<option value="Goulds">')
        self.assertContains(r, "data-co-url-producto")
        self.assertEqual(self.client.get(self.url("cotizacion_producto_acoplamiento", self.bomba.pk)).json()["marca"],
                         "Goulds")
        # Sin escribirla, la partida de catálogo queda con la marca del producto; escrita, manda la escrita.
        self.client.post(self.url("cotizacion_nueva"), self.datos(**{"partidas-0-marca": "", "partidas-1-marca": "Otra"}))
        cot = Cotizacion.objects.get()
        self.assertEqual(cot.venta.partidas.get(orden=1).coebsa.marca, "Goulds")
        self.assertEqual(cot.venta.partidas.get(orden=2).coebsa.marca, "Otra")

    def test_unidad_de_medida_elegible_por_partida(self):
        self.client.force_login(self.vendedor)
        r = self.client.get(self.url("cotizacion_nueva"))
        for clave, nombre in UnidadMedida.choices:
            self.assertContains(r, f'<option value="{clave}">{nombre}</option>', html=False)
        self.assertContains(r, "La del producto")
        self.client.post(self.url("cotizacion_nueva"), self.datos(**{"partidas-1-unidad": "kit"}))
        cot = Cotizacion.objects.get()
        sin_elegir = cot.venta.partidas.get(orden=1)
        elegida = cot.venta.partidas.get(orden=2)
        self.assertEqual(sin_elegir.coebsa.unidad, "")
        self.assertEqual(sin_elegir.unidad_texto, self.bomba.unidad_legible)
        self.assertEqual((elegida.coebsa.unidad, elegida.unidad, elegida.unidad_texto), ("kit", "XKI", "kit"))
        # Al reabrir y volver a guardar, la unidad elegida se conserva; y una versión nueva la copia.
        editar = self.client.get(self.url("cotizacion_editar", cot.pk))
        self.assertContains(editar, '<option value="kit" selected>Kit</option>')

    def test_el_renglon_muestra_la_foto_del_producto_con_zoom_y_carga_de_otra(self):
        FichaProducto.objects.update_or_create(producto=self.bomba, defaults={"imagen": "productos/bomba.jpg"})
        self.client.force_login(self.vendedor)
        self.client.post(self.url("cotizacion_nueva"), self.datos())
        cot = Cotizacion.objects.get()
        r = self.client.get(self.url("cotizacion_editar", cot.pk))
        self.assertContains(r, 'data-co-producto-foto="/media/productos/bomba.jpg"')
        self.assertContains(r, '<img class="co-mini" data-co-foto-previa src="/media/productos/bomba.jpg"')
        self.assertContains(r, 'class="co-zoom-grande" data-co-foto-grande src="/media/productos/bomba.jpg"')
        self.assertContains(r, 'name="partidas-0-imagen"')
        # El renglón sin producto (la instalación) muestra el icono de agregar foto, no una imagen rota.
        self.assertContains(r, "data-co-foto-sin>")

    def test_toda_cotizacion_guardada_queda_en_el_crm_del_vendedor(self):
        self.client.force_login(self.vendedor)
        self.client.post(self.url("cotizacion_nueva"), self.datos())
        cot = Cotizacion.objects.get()
        oportunidad = Oportunidad.objects.get()
        self.assertEqual((cot.oportunidad_id, oportunidad.contacto_id, oportunidad.responsable_id),
                         (oportunidad.pk, self.cliente.pk, self.vendedor.pk))
        self.assertEqual(oportunidad.documento_id, str(cot.venta_id))
        self.assertEqual(oportunidad.monto, D("3250.00"))
        # La ficha de la cotización enlaza su oportunidad y el CRM la lista, al vendedor y a dirección.
        self.assertContains(self.client.get(self.url("cotizacion_detalle", cot.pk)), f"Cotización {cot.folio_base}")
        self.assertContains(self.client.get(self.url("crm")), f"Cotización {cot.folio_base}")
        self.client.force_login(self.usuario("direccion"))
        self.assertContains(self.client.get(self.url("cotizacion_detalle", cot.pk)), f"Cotización {cot.folio_base}")
        self.assertContains(self.client.get(self.url("crm")), f"Cotización {cot.folio_base}")
