"""Lo que Taller no ve de la ficha de producto y la OT, las listas de «Vendedor» y el 403 de los reportes."""

from io import BytesIO

from django.urls import reverse
from djangom.auditoria import Evento, registrar
from djangom.catalogo import servicios as catalogo
from openpyxl import load_workbook

from almacen.models import FichaProducto
from catalogos.forms import ClienteRapidoForm
from comercial import servicios as comercial
from comercial.forms_cotizaciones import CotizacionForm
from finanzas.forms import EsquemaForm
from finanzas.models import EsquemaComision
from nucleo.roles import usuarios_que_venden
from nucleo.tests import fabrica
from nucleo.tests.base import Base
from operacion import servicios as operacion


class FichaProductoTaller(Base):
    def setUp(self):
        self.producto = fabrica.producto("00-9001-01", precio="4321.50", costo="1234.50")
        FichaProducto.objects.create(producto=self.producto, margen_sugerido="38")
        catalogo.actualizar_producto(self.producto, {"costo": "27063"}, self.usuario("direccion", "d@prueba.mx"))
        registrar(self.producto, None, Evento.CAMPO, {"margen_sugerido": ["38", "41"], "Mínimo": ["1", "2"]})
        self.url = reverse("catalogos:producto_detalle", args=[self.producto.pk])

    def test_taller_sin_precio_ni_margen(self):
        self.entrar("taller")
        r = self.client.get(self.url)
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, "Precio de lista")
        self.assertNotContains(r, "4,321.50")
        self.assertNotContains(r, "Margen sugerido")

    def test_taller_historial_sin_valores(self):
        self.entrar("taller")
        r = self.client.get(self.url, {"pestana": "historial"})
        self.assertNotContains(r, "27,063")
        self.assertNotContains(r, "27063")
        self.assertNotContains(r, "Costo de referencia")
        self.assertNotContains(r, "argen")
        self.assertContains(r, "Mínimo")

    def test_taller_listado_y_excel_sin_precio(self):
        self.entrar("taller")
        lista = reverse("catalogos:productos")
        self.assertNotContains(self.client.get(lista), "4,321.50")
        r = self.client.get(lista, {"exportar": "1"})
        celdas = [c for fila in load_workbook(BytesIO(r.content)).active.values for c in fila if c is not None]
        self.assertIn("00-9001-01", celdas)
        self.assertNotIn("Precio de lista", celdas)
        self.assertNotIn(4321.5, celdas)

    def test_ventas_ve_precio_y_margen_pero_no_costo(self):
        self.entrar("ventas")
        r = self.client.get(self.url)
        self.assertContains(r, "4,321.50")
        self.assertContains(r, "Margen sugerido")
        r = self.client.get(self.url, {"pestana": "historial"})
        self.assertNotContains(r, "Costo de referencia")
        self.assertContains(r, "argen")

    def test_compras_ve_el_costo_en_el_historial(self):
        self.entrar("compras")
        self.assertContains(self.client.get(self.url, {"pestana": "historial"}), "Costo de referencia")


class EnlacesDeLaOT(Base):
    def setUp(self):
        self.razon = fabrica.razon("COE")
        self.cliente = fabrica.cliente()
        self.vendedor = self.usuario("ventas", "v@prueba.mx")
        self.cot = comercial.guardar_cotizacion(None, self.vendedor, razon_social=self.razon,
                                                datos={"cliente": self.cliente},
                                                partidas=[{"descripcion": "Bomba", "cantidad": 1, "precio_unitario": "10"}])  # fmt: skip
        self.ot = operacion.crear_ot(self.vendedor, razon_social=self.razon,
                                     datos={"cliente": self.cliente, "descripcion": "Ensamble", "cotizacion": self.cot})  # fmt: skip
        self.url = reverse("operacion:ot_detalle", args=[self.ot.pk])
        self.url_cliente = reverse("catalogos:cliente_detalle", args=[self.cliente.pk])
        self.url_cot = reverse("comercial:cotizacion_detalle", args=[self.cot.pk])

    def test_taller_ve_texto_sin_enlace(self):
        self.entrar("taller")
        r = self.client.get(self.url)
        self.assertNotContains(r, self.cliente.nombre)  # 2026-11-13: Taller ve la referencia, no al cliente final
        self.assertContains(r, self.cot.folio)
        self.assertNotContains(r, self.url_cliente)
        self.assertNotContains(r, self.url_cot)

    def test_ventas_ajeno_no_la_encuentra(self):
        # 2026-11-19: Ventas solo abre las OT de sus ventas; la ajena ya no se asoma ni con enlaces.
        self.entrar("ventas")
        self.assertEqual(self.client.get(self.url).status_code, 404)

    def test_vendedor_y_direccion_con_enlaces(self):
        self.client.force_login(self.vendedor)
        self.assertContains(self.client.get(self.url), self.url_cot)
        self.entrar("direccion")
        r = self.client.get(self.url)
        self.assertContains(r, self.url_cot)
        self.assertContains(r, self.url_cliente)


class ListasDeVendedor(Base):
    def setUp(self):
        self.vende = [self.usuario(r, f"{r}@prueba.mx") for r in ("ventas", "direccion", "administracion")]
        self.no_vende = [self.usuario(r, f"{r}@prueba.mx") for r in ("taller", "almacen", "compras", "cliente_portal")]

    def assertSoloVenden(self, queryset):
        pks = set(queryset.values_list("pk", flat=True))
        self.assertTrue({u.pk for u in self.vende} <= pks)
        self.assertFalse({u.pk for u in self.no_vende} & pks)

    def test_helper_excluye_inactivos_y_conserva_al_asignado(self):
        self.assertSoloVenden(usuarios_que_venden())
        baja = self.vende[0]
        baja.is_active = False
        baja.save()
        self.assertNotIn(baja, usuarios_que_venden())
        self.assertIn(baja, usuarios_que_venden(conservar=[baja.pk]))
        self.assertIn(self.no_vende[0], usuarios_que_venden(conservar=[self.no_vende[0].pk]))

    def test_formulario_de_cotizacion(self):
        from djangom.contactos.models import Contacto

        form = CotizacionForm(clientes=Contacto.objects.none())
        self.assertSoloVenden(form.fields["vendedor"].queryset)
        form = CotizacionForm(clientes=Contacto.objects.none(), vendedor_actual=self.no_vende[0].pk)
        self.assertIn(self.no_vende[0], form.fields["vendedor"].queryset)

    def test_alta_rapida_de_cliente(self):
        self.assertSoloVenden(ClienteRapidoForm().fields["vendedor"].queryset)

    def test_esquema_de_comision_conserva_el_suyo(self):
        self.assertSoloVenden(EsquemaForm().fields["vendedor"].queryset)
        esquema = EsquemaComision(nombre="X", vendedor=self.no_vende[1])
        self.assertIn(self.no_vende[1], EsquemaForm(instance=esquema).fields["vendedor"].queryset)

    def test_ficha_de_cliente(self):
        cliente = fabrica.cliente("Con vendedor antiguo")
        cliente.responsable = self.no_vende[0]
        cliente.save()
        self.client.force_login(self.vende[1])
        r = self.client.get(reverse("catalogos:cliente_editar", args=[cliente.pk]))
        self.assertContains(r, f'value="{self.no_vende[0].pk}"')
        self.assertNotContains(r, f'value="{self.no_vende[1].pk}"')

    def test_filtro_del_reporte(self):
        self.client.force_login(self.vende[1])
        r = self.client.get(reverse("reportes:reporte", args=["ventas"]))
        self.assertSoloVenden(usuarios_que_venden().filter(pk__in=[u.pk for u in r.context["vendedores"]]))
        self.assertFalse({u.pk for u in self.no_vende} & {u.pk for u in r.context["vendedores"]})


class ReportesSinPermiso(Base):
    def test_almacen_recibe_403_en_existencias(self):
        self.entrar("almacen")
        r = self.client.get(reverse("reportes:reporte", args=["existencias"]))
        self.assertEqual(r.status_code, 403)
        self.assertContains(r, "No tienes permiso", status_code=403)

    def test_hermanos_y_clave_inexistente(self):
        self.entrar("almacen")
        for clave in ("cobranza", "comisiones"):
            self.assertEqual(self.client.get(reverse("reportes:reporte", args=[clave])).status_code, 403, clave)
        self.assertEqual(self.client.get(reverse("reportes:reporte", args=["no-existe"])).status_code, 404)
