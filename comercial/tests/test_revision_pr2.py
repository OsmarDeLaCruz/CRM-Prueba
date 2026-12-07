"""Regresiones de la revisión del PR 2 (2026-11-13): el acoplamiento con una cifra mal escrita, el borrador autoguardado
(quién lo borra, quién lo ve, el CRM y el aviso de «Nueva cotización») y las hojas de ficha técnica de más en el PDF."""

from decimal import Decimal as D

from django.urls import reverse
from djangom.embudo.models import Oportunidad

from comercial import servicios as s
from comercial.models import Cotizacion, Levantamiento
from comercial.vistas_cotizaciones import html_pdf

from . import test_vistas_cotizaciones as base
from .test_acoplamiento import post

Pantallas = base.Pantallas

HOJA = '<section class="co-ficha">'


class CostoInternoConCifraMalEscrita(Pantallas):
    def test_mas_filas_con_coma_decimal_no_truena(self):
        cot = self.cot()
        partida = cot.venta.partidas.get(orden=1)
        self.client.force_login(self.vendedor)
        filas = [{"descripcion": "Cople", "cantidad": "1,5", "costo_unitario": "10"},
                 {"descripcion": "Base", "cantidad": "2", "costo_unitario": "100"}]  # fmt: skip
        r = self.client.post(self.url("cotizacion_acoplamiento", cot.pk, partida.pk), post(filas, accion="filas"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, 'value="Cople"')
        self.assertEqual(r.context["costo_interno"], D("200.00"), "la fila mal escrita no suma; las demás sí")


class ConBorrador(Pantallas):
    """Lo de test_borrador_pendiente.BorradorPendiente sin heredar sus pruebas (correrían dos veces)."""

    datos = base.Editor.datos

    def setUp(self):
        super().setUp()
        self.client.force_login(self.vendedor)

    def autoguardar(self, **extra):
        return self.client.post(self.url("cotizacion_nueva"), self.datos(autoguardado="1", **extra),
                                headers={"X-Requested-With": "XMLHttpRequest", "Accept": "application/json"})  # fmt: skip


class Autoguardada(ConBorrador):
    def setUp(self):
        super().setUp()
        self.direccion = self.usuario("direccion", "direccion@prueba.mx")

    def borrador(self):
        self.autoguardar()
        return Cotizacion.objects.get()

    def test_quien_ve_todo_no_borra_el_borrador_de_otro(self):
        cot = self.borrador()
        self.client.force_login(self.direccion)
        self.client.post(self.url("cotizacion_borrador_eliminar", cot.pk), {"next": self.url("cotizacion_nueva")})
        self.assertTrue(Cotizacion.objects.filter(pk=cot.pk).exists())

    def test_el_autoguardado_no_abre_oportunidad_y_guardar_si(self):
        cot = self.borrador()
        self.autoguardar(**{"partidas-INITIAL_FORMS": "0", "cotizacion": cot.pk})
        self.assertEqual(Oportunidad.objects.count(), 0)
        datos = self.datos(**{"partidas-INITIAL_FORMS": "0", "cotizacion": cot.pk})
        self.assertEqual(self.client.post(self.url("cotizacion_editar", cot.pk), datos).status_code, 302)
        cot.refresh_from_db()
        self.assertEqual(Oportunidad.objects.count(), 1)
        self.assertIsNotNone(cot.oportunidad_id)

    def test_autoguardar_la_edicion_de_una_guardada_no_abre_oportunidad(self):
        self.client.post(self.url("cotizacion_nueva"), self.datos())
        cot = Cotizacion.objects.get()
        Oportunidad.objects.all().delete()
        datos = self.datos(autoguardado="1", **{"partidas-INITIAL_FORMS": "0", "cotizacion": cot.pk})
        r = self.client.post(self.url("cotizacion_editar", cot.pk), datos,
                             headers={"X-Requested-With": "XMLHttpRequest", "Accept": "application/json"})  # fmt: skip
        self.assertEqual(r.status_code, 200)
        self.assertEqual(Oportunidad.objects.count(), 0)

    def test_los_demas_no_la_ven_hasta_que_su_autor_la_guarda(self):
        cot = self.borrador()
        self.client.force_login(self.direccion)
        self.assertNotContains(self.client.get(self.url("cotizaciones")), cot.folio)
        self.assertEqual(self.client.get(self.url("cotizacion_detalle", cot.pk)).status_code, 404)
        self.client.force_login(self.vendedor)
        self.assertEqual(self.client.get(self.url("cotizacion_detalle", cot.pk)).status_code, 200)
        Cotizacion.objects.filter(pk=cot.pk).update(autoguardada_por=None)
        self.client.force_login(self.direccion)
        self.assertContains(self.client.get(self.url("cotizaciones")), cot.folio)

    def test_no_cuenta_como_ultima_cotizacion_del_cliente(self):
        self.borrador()
        self.client.force_login(self.direccion)
        r = self.client.get(reverse("catalogos:clientes"))
        cliente = next(c for c in r.context["clientes"] if c.pk == self.cliente.pk)
        self.assertIsNone(cliente.ultima)

    def test_las_fichas_de_cliente_y_producto_no_la_enseñan_a_otro(self):
        cot = self.borrador()
        fichas = [reverse("catalogos:cliente_detalle", args=[self.cliente.pk]),
                  reverse("catalogos:producto_detalle", args=[self.bomba.pk])]  # fmt: skip
        self.client.force_login(self.direccion)
        for url in fichas:
            self.assertNotContains(self.client.get(url), cot.folio, msg_prefix=url)
        self.client.force_login(self.vendedor)
        for url in fichas:
            self.assertContains(self.client.get(url), cot.folio, msg_prefix=url)

    def test_el_levantamiento_no_enseña_la_autoguardada_de_otro(self):
        lev = Levantamiento.objects.create(razon_social=self.coe, cliente=self.cliente, vendedor=self.vendedor)
        cot = self.borrador()
        Cotizacion.objects.filter(pk=cot.pk).update(levantamiento=lev)
        self.client.force_login(self.direccion)
        self.assertNotContains(self.client.get(self.url("levantamientos")), cot.folio)
        self.assertNotContains(self.client.get(self.url("levantamiento_detalle", lev.pk)), cot.folio)
        self.client.force_login(self.vendedor)
        self.assertContains(self.client.get(self.url("levantamiento_detalle", lev.pk)), cot.folio)


class AvisoDeBorradores(ConBorrador):
    def test_desde_un_cliente_abre_el_editor(self):
        self.autoguardar()
        r = self.client.get(self.url("cotizacion_nueva"), {"cliente": self.cliente.pk})
        self.assertContains(r, "data-co-cotizacion")

    def test_sin_aviso_abre_el_editor(self):
        self.autoguardar()
        self.assertContains(self.client.get(self.url("cotizacion_nueva"), {"sin_aviso": "1"}), "data-co-cotizacion")

    def test_el_aviso_ofrece_empezar_una_nueva(self):
        self.autoguardar()
        r = self.client.get(self.url("cotizacion_nueva"))
        self.assertNotContains(r, "data-co-cotizacion")
        self.assertContains(r, f'href="{self.url("cotizacion_nueva")}?sin_aviso=1"')
        self.assertContains(r, "Empezar una nueva")

    def test_eliminar_regresa_al_next(self):
        self.autoguardar()
        cot = Cotizacion.objects.get()
        destino = f"{self.url('cotizacion_nueva')}?cliente={self.cliente.pk}"
        r = self.client.post(self.url("cotizacion_borrador_eliminar", cot.pk), {"next": destino})
        self.assertRedirects(r, destino, fetch_redirect_response=False)

    def test_un_next_externo_cae_a_nueva(self):
        self.autoguardar()
        cot = Cotizacion.objects.get()
        r = self.client.post(self.url("cotizacion_borrador_eliminar", cot.pk), {"next": "https://evil.example/"})
        self.assertRedirects(r, self.url("cotizacion_nueva"), fetch_redirect_response=False)

    def test_salen_todos_los_borradores(self):
        for _ in range(6):
            self.autoguardar()
        r = self.client.get(self.url("cotizacion_nueva"))
        self.assertEqual(len(r.context["borradores"]), 6)


class FichasSoloPorLaPartida(Pantallas):
    def setUp(self):
        super().setUp()
        self.lev = Levantamiento.objects.create(razon_social=self.coe, cliente=self.cliente, fluido="Agua",
                                                flujo_valor=D("1000"), flujo_unidad="GPM")  # fmt: skip

    def test_el_levantamiento_no_saca_hoja_de_partidas_sin_captura(self):
        cot = s.guardar_cotizacion(None, self.vendedor, razon_social=self.coe,
                                   datos={"cliente": self.cliente, "levantamiento": self.lev},
                                   partidas=[{"descripcion": f"Servicio {n}", "cantidad": 1, "precio_unitario": "100"}
                                             for n in range(3)])  # fmt: skip
        self.assertNotIn(HOJA, html_pdf(cot))

    def test_un_equipo_saca_su_hoja_con_los_datos_del_levantamiento(self):
        cot = s.guardar_cotizacion(None, self.vendedor, razon_social=self.coe,
                                   datos={"cliente": self.cliente, "levantamiento": self.lev},
                                   partidas=[{"descripcion": "Equipo de bombeo", "cantidad": 1, "precio_unitario": "100",
                                              "tipo": "equipo"},
                                             {"descripcion": "Flete", "cantidad": 1, "precio_unitario": "50"}])  # fmt: skip
        html = html_pdf(cot)
        self.assertEqual(html.count(HOJA), 1)
        self.assertIn("1,000 GPM", html)
