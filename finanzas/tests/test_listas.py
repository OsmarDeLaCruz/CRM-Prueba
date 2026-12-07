"""Listas de finanzas con vistas guardadas, chips y exportar las elegidas: los contadores respetan el alcance."""

from django.urls import reverse

from comercial.tests.test_listas import contar_igual_que_la_lista, folios_del_excel
from finanzas.models import Comision
from finanzas.tests.test_vistas_finanzas import Datos


class Costos(Datos):
    def test_contar_de_cada_vista_coincide_con_la_lista(self):
        url = reverse("finanzas:costos")
        cuentas = contar_igual_que_la_lista(self, "finanzas:costos", url, self.usuario("administracion"))
        self.assertEqual(cuentas["Pendientes"], 2)
        r = self.client.get(url, {"revision": "todas"})
        self.assertContains(r, "dm-chip-filtro")
        self.assertContains(r, 'data-dm-resultados="fi-costos-filtros"')


class Comisiones(Datos):
    def test_contar_coincide_y_exportar_elegidas_ignora_las_ajenas(self):
        url = reverse("finanzas:comisiones")
        cuentas = contar_igual_que_la_lista(self, "finanzas:comisiones", url, self.vendedor)
        self.assertEqual(cuentas["Este mes"], 1)
        mia = Comision.objects.get(costo_venta=self.costo)
        ajena = Comision.objects.get(costo_venta=self.costo_otro)
        r = self.client.post(url + "?formato=xlsx", {"ids": [mia.pk, ajena.pk]})
        textos = folios_del_excel(r)
        self.assertIn(self.costo.documento_folio, textos)
        self.assertNotIn(self.costo_otro.documento_folio, textos)
        self.assertEqual(self.client.post(url, {"ids": [mia.pk]}).status_code, 405)
        self.assertContains(self.client.get(url), f'name="ids" value="{mia.pk}" form="sel-comisiones"')
