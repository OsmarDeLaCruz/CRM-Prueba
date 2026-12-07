"""Pantallas de cotizaciones: permisos por rol, lo propio de Ventas, empresa activa y el camino feliz de cada acción."""

from decimal import Decimal as D

from django.urls import reverse
from djangom.embudo.models import MotivoPerdida

from comercial import servicios as s
from comercial.models import Cotizacion, EstadoCotizacion
from nucleo.empresa import SESION_EMPRESA
from nucleo.tests import fabrica
from nucleo.tests.base import Base

E = EstadoCotizacion


class Pantallas(Base):
    def setUp(self):
        self.coe = fabrica.razon("COE")
        self.cdm = fabrica.razon("CDM")
        self.cliente = fabrica.cliente()
        self.bomba = fabrica.producto("00-1030-55", precio="1000", costo="600", existencia=10)
        self.vendedor = self.usuario("ventas", "vende@prueba.mx")
        self.otro = self.usuario("ventas", "otro@prueba.mx")

    def cot(self, usuario=None, razon=None, **datos):
        return s.guardar_cotizacion(None, usuario or self.vendedor, razon_social=razon or self.coe,
                                    datos={"cliente": self.cliente, **datos},
                                    partidas=[{"producto": self.bomba, "cantidad": 2},
                                              {"descripcion": "Flete", "cantidad": 1, "precio_unitario": "500"}])

    def url(self, nombre, *args):
        return reverse(f"comercial:{nombre}", args=args)


class Permisos(Pantallas):
    def test_cliente_portal_y_taller_no_entran(self):
        for rol in ("cliente_portal", "taller"):
            self.client.force_login(self.usuario(rol))
            self.assertIn(self.client.get(self.url("cotizaciones")).status_code, (302, 403))

    def test_ventas_solo_ve_las_suyas(self):
        mia, ajena = self.cot(), self.cot(usuario=self.otro)
        self.client.force_login(self.vendedor)
        r = self.client.get(self.url("cotizaciones"))
        self.assertContains(r, mia.folio)
        self.assertNotContains(r, f">{ajena.folio}<")
        self.assertEqual(self.client.get(self.url("cotizacion_detalle", ajena.pk)).status_code, 404)
        self.assertEqual(self.client.get(self.url("cotizacion_pdf", ajena.pk) + "?html=1").status_code, 404)
        self.assertEqual(self.client.post(self.url("cotizacion_duplicar", ajena.pk)).status_code, 404)

    def test_compras_ve_pero_no_cambia(self):
        cot = self.cot()
        self.client.force_login(self.usuario("compras"))
        r = self.client.get(self.url("cotizacion_detalle", cot.pk))
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, "Marcar como enviada")
        self.assertIn(self.client.post(self.url("cotizacion_estado", cot.pk), {"destino": "enviada"}).status_code,
                      (302, 403))
        cot.refresh_from_db()
        self.assertEqual(cot.estado, E.BORRADOR)

    def test_empresa_activa_filtra_el_listado(self):
        coe, cdm = self.cot(), self.cot(razon=self.cdm)
        self.entrar("direccion")
        sesion = self.client.session
        sesion[SESION_EMPRESA] = self.cdm.pk
        sesion.save()
        r = self.client.get(self.url("cotizaciones"))
        self.assertContains(r, cdm.folio)
        self.assertNotContains(r, f">{coe.folio}<")


class Listado(Pantallas):
    def test_abiertas_llevan_cambiar_estado_y_la_vigencia_va_en_estado(self):
        abierta = self.cot()
        self.entrar("direccion")
        r = self.client.get(self.url("cotizaciones"))
        self.assertContains(r, abierta.folio)
        self.assertContains(r, ">Cambiar estado</summary>")
        self.assertContains(r, '<th scope="col">Acciones</th>', html=False)
        self.assertNotContains(r, ">Vigencia</th>")

    def test_filtros_busqueda_y_exportar(self):
        cot = self.cot()
        self.client.force_login(self.vendedor)
        self.assertContains(self.client.get(self.url("cotizaciones"), {"q": "Flete"}), cot.folio)
        self.assertNotContains(self.client.get(self.url("cotizaciones"), {"estado": "enviada"}), f">{cot.folio}<")
        r = self.client.get(self.url("cotizaciones"), {"periodo": "mes", "mes": cot.venta.fecha.month,
                                                       "anio": cot.venta.fecha.year})
        self.assertContains(r, cot.folio)
        r = self.client.get(self.url("cotizaciones_exportar"))
        self.assertEqual(r.status_code, 200)
        self.assertIn("spreadsheet", r["Content-Type"])


class Editor(Pantallas):
    def datos(self, **extra):
        base = {
            "cliente": self.cliente.pk, "razon_social": self.coe.pk, "fecha": "2026-10-20", "vigencia_dias": "7",
            "moneda": "MXN", "lugar_entrega": "LAB, Guadalajara", "vendedor": self.vendedor.pk,
            "etiquetas": "proyecto, licitación", "aplica_iva": "on", "tasa_iva": "16",
            "partidas-TOTAL_FORMS": "2", "partidas-INITIAL_FORMS": "0",
            "partidas-0-producto": self.bomba.pk, "partidas-0-cantidad": "3", "partidas-0-precio_unitario": "1000",
            "partidas-0-ORDER": "1", "partidas-1-descripcion": "Instalación", "partidas-1-cantidad": "1",
            "partidas-1-precio_unitario": "250", "partidas-1-ORDER": "2", "partidas-1-tiempo_entrega": "2 semanas",
        }  # fmt: skip
        return {**base, **extra}

    def test_nueva_editar_y_calcular(self):
        self.client.force_login(self.vendedor)
        self.assertEqual(self.client.get(self.url("cotizacion_nueva") + f"?cliente={self.cliente.pk}").status_code, 200)
        r = self.client.post(self.url("cotizacion_calcular"), self.datos())
        self.assertEqual(r.status_code, 200)
        self.assertIn("3,770.00", r.json()["totales"])
        r = self.client.post(self.url("cotizacion_nueva"), self.datos())
        cot = Cotizacion.objects.get()
        self.assertRedirects(r, self.url("cotizacion_detalle", cot.pk), fetch_redirect_response=False)
        self.assertEqual(cot.venta.total, D("3770.00"))
        self.assertEqual(cot.etiquetas, ["proyecto", "licitación"])
        self.assertEqual(cot.venta.partidas.get(orden=2).coebsa.tiempo_entrega, "2 semanas")
        self.assertEqual(self.client.get(self.url("cotizacion_editar", cot.pk)).status_code, 200)
        partida = cot.venta.partidas.get(orden=1)
        r = self.client.post(self.url("cotizacion_acoplamiento", cot.pk, partida.pk), {
            "partidas-TOTAL_FORMS": "1", "partidas-INITIAL_FORMS": "0", "partidas-0-descripcion": "Base",
            "partidas-0-cantidad": "1", "partidas-0-costo_unitario": "800", "partidas-0-moneda": "MXN",
            "guardar_como": "Base estándar",
        })  # fmt: skip
        self.assertEqual(r.status_code, 302)
        self.assertEqual(partida.componentes.count(), 1)
        datos = self.datos(**{"partidas-INITIAL_FORMS": "2", "partidas-0-id": partida.pk,
                              "partidas-1-id": cot.venta.partidas.get(orden=2).pk, "partidas-0-cantidad": "4"})
        r = self.client.post(self.url("cotizacion_editar", cot.pk), datos)
        self.assertEqual(r.status_code, 302)
        cot.refresh_from_db()
        nueva = cot.venta.partidas.get(orden=1)
        self.assertEqual(nueva.cantidad, D("4"))
        self.assertEqual(nueva.componentes.count(), 1, "el acoplamiento se conserva al editar")

    def test_errores_por_campo(self):
        self.client.force_login(self.vendedor)
        r = self.client.post(self.url("cotizacion_nueva"), self.datos(moneda="USD", tipo_cambio=""))
        self.assertEqual(r.status_code, 422)
        self.assertContains(r, "tipo de cambio", status_code=422)

    def test_productos_con_precio_en_moneda(self):
        self.client.force_login(self.vendedor)
        r = self.client.get(self.url("cotizacion_productos"), {"q": "00-1030", "lista": "USD|20"})
        self.assertEqual(r.json()["resultados"][0]["moneda"], "USD")


class Acciones(Pantallas):
    def test_enviar_perder_y_transicion_invalida(self):
        cot = self.cot()
        self.client.force_login(self.vendedor)
        r = self.client.post(self.url("cotizacion_estado", cot.pk), {"destino": "perdida", "motivo": "x"})
        cot.refresh_from_db()
        self.assertEqual(cot.estado, E.BORRADOR)
        self.client.post(self.url("cotizacion_estado", cot.pk), {"destino": "enviada"})
        cot.refresh_from_db()
        self.assertEqual(cot.estado, E.ENVIADA)
        motivo = MotivoPerdida.objects.get_or_create(nombre="Precio")[0]
        r = self.client.post(self.url("cotizacion_estado", cot.pk),
                             {"destino": "perdida", "motivo_lista": motivo.pk, "competidor": "Otra"})
        self.assertEqual(r.status_code, 302)
        cot.refresh_from_db()
        self.assertEqual((cot.estado, cot.motivo_perdida, cot.competidor), (E.PERDIDA, "Precio", "Otra"))

    def test_convertir_version_duplicar_y_pdf(self):
        cot = s.cambiar_estado(self.cot(), self.vendedor, E.ENVIADA)
        self.client.force_login(self.vendedor)
        r = self.client.get(self.url("cotizacion_detalle", cot.pk))
        self.assertContains(r, "Aceptar y convertir")
        partidas = list(cot.venta.partidas.order_by("orden"))
        r = self.client.post(self.url("cotizacion_convertir", cot.pk), {
            "oc_cliente": "OC-77", f"accion_{partidas[0].pk}": "apartado", f"cantidad_{partidas[0].pk}": "2",
            f"accion_{partidas[1].pk}": "ninguna", f"cantidad_{partidas[1].pk}": "1",
        })  # fmt: skip
        self.assertEqual(r.status_code, 302)
        cot.refresh_from_db()
        self.assertEqual((cot.estado, cot.oc_cliente), (E.ACEPTADA, "OC-77"))
        self.assertEqual(cot.apartados.count(), 1)
        r = self.client.post(self.url("cotizacion_version", cot.pk))
        nueva = Cotizacion.objects.get(padre=cot)
        self.assertRedirects(r, self.url("cotizacion_editar", nueva.pk), fetch_redirect_response=False)
        self.assertTrue(nueva.folio.endswith("-V2"))
        r = self.client.post(self.url("cotizacion_duplicar", nueva.pk))
        copia = Cotizacion.objects.latest("pk")
        self.assertEqual((copia.version, copia.estado, copia.oc_cliente), (1, E.BORRADOR, ""))
        html = self.client.get(self.url("cotizacion_pdf", nueva.pk) + "?html=1").content.decode()
        self.assertEqual(html.count(">Cotización<"), 1)
        self.assertIn(nueva.folio, html)
        self.assertNotIn(f"{nueva.folio} V2", html)
        self.assertNotIn("<style>:root {", html)  # razón sin color: el PDF neutro de siempre
        self.coe.color_primario = "#14505F"
        self.coe.save()
        html = self.client.get(self.url("cotizacion_pdf", nueva.pk) + "?html=1").content.decode()
        self.assertIn(".dm-doc-tabla th { background: #14505f; color: #fff;", html)

    def test_convertir_sin_oc_vuelve_con_error(self):
        cot = s.cambiar_estado(self.cot(), self.vendedor, E.ENVIADA)
        self.client.force_login(self.vendedor)
        r = self.client.post(self.url("cotizacion_convertir", cot.pk), {"oc_cliente": ""})
        self.assertEqual(r.status_code, 422)
