"""Acuerdos de la reunión del 13 de noviembre en almacén: el apartado de una venta, de punta a punta, y lo que Almacén
ya no ve (cotizaciones y reportes de ventas)."""

from decimal import Decimal as D

from django.core.exceptions import ValidationError
from django.urls import reverse
from djangom.inventario import servicios as inventario

from almacen import servicios as s
from almacen.models import Apartado, EstadoApartado, Etapa, Origen
from comercial import servicios as comercial
from nucleo.tests import fabrica
from nucleo.tests.base import Base


class ApartadoDeUnaVenta(Base):
    def setUp(self):
        self.coe = fabrica.razon("COE")
        self.vendedor = self.usuario("ventas", "vende@prueba.mx")
        self.direccion = self.usuario("direccion", "dir@prueba.mx")
        self.almacenista = self.usuario("almacen", "almacen@prueba.mx")
        self.p = fabrica.producto("00-1030-55", precio="1000", costo="600", existencia=10)
        cot = comercial.guardar_cotizacion(None, self.vendedor, razon_social=self.coe,
                                           datos={"cliente": fabrica.cliente()},
                                           partidas=[{"producto": self.p, "cantidad": 3, "precio_unitario": 1000}])  # fmt: skip
        cot = comercial.cambiar_estado(cot, self.vendedor, "enviada")
        comercial.convertir(cot, self.vendedor, oc_cliente="OC-1",
                            acciones=[{"partida": p, "accion": "apartado"} for p in cot.venta.partidas.all()])  # fmt: skip
        self.apartado = Apartado.objects.get()

    def test_al_vender_el_apartado_le_aparece_a_almacen(self):
        self.client.force_login(self.almacenista)
        r = self.client.get(reverse("almacen:apartados"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "00-1030-55")
        self.assertEqual((self.apartado.origen, self.apartado.etapa, self.apartado.estado),
                         (Origen.COTIZACION, Etapa.PENDIENTE, EstadoApartado.ACTIVO))  # fmt: skip

    def test_queda_separado_del_inventario_y_nadie_mas_lo_toma(self):
        self.assertEqual((inventario.existencia(self.p), inventario.disponible(self.p)), (10, 7))
        otra = {"origen": Origen.COTIZACION, "razon_social": self.coe, "usuario": self.vendedor,
                "cliente": self.apartado.cliente, "cotizacion": self.apartado.cotizacion}  # fmt: skip
        with self.assertRaises(ValidationError):
            s.apartar(self.p, 8, **otra)
        s.apartar(self.p, 7, **otra)
        self.assertEqual(inventario.disponible(self.p), 0)

    def test_almacen_lo_prepara_hasta_dejarlo_listo_para_envio(self):
        self.client.force_login(self.almacenista)
        url = reverse("almacen:apartado_avanzar", args=[self.apartado.pk])
        for esperado in (Etapa.EN_PREPARACION, Etapa.LISTO_ENVIO):
            self.assertEqual(self.client.post(url).status_code, 302)
            self.apartado.refresh_from_db()
            self.assertEqual(self.apartado.etapa, esperado)
        self.assertContains(self.client.get(reverse("almacen:apartados")), "Listo para envío")

    def test_lo_de_un_cliente_sale_con_su_remision_no_desde_la_bandeja(self):
        self.client.force_login(self.almacenista)
        r = self.client.post(reverse("almacen:apartado_entregar", args=[self.apartado.pk]), follow=True)
        self.assertContains(r, "sale con su remisión")
        self.apartado.refresh_from_db()
        self.assertEqual(self.apartado.estado, EstadoApartado.ACTIVO)
        self.assertEqual(inventario.existencia(self.p), 10)

    def test_al_liberarlo_vuelve_al_inventario_disponible(self):
        s.liberar(self.apartado, self.almacenista, "El cliente cambió de idea")
        self.assertEqual(inventario.disponible(self.p), D("10"))


class LoQueAlmacenYaNoVe(Base):
    def setUp(self):
        fabrica.razon("COE")
        self.entrar("almacen")

    def test_no_ve_cotizaciones(self):
        self.assertEqual(self.client.get(reverse("comercial:cotizaciones")).status_code, 403)
        self.assertNotContains(self.client.get(reverse("inicio")), reverse("comercial:cotizaciones"))

    def test_no_ve_los_reportes_de_ventas_pero_si_los_de_inventario(self):
        r = self.client.get(reverse("reportes:inicio"))
        self.assertEqual(r.status_code, 200)
        for clave in ("ventas-vendedor", "ventas", "ventas-producto", "cotizado"):
            self.assertEqual(self.client.get(reverse("reportes:reporte", args=[clave])).status_code, 403, clave)
        self.assertEqual(self.client.get(reverse("reportes:reporte", args=["kardex"])).status_code, 200)
        self.assertNotContains(r, "Ventas por vendedor")

    def test_si_ve_apartados_y_ordenes_de_trabajo(self):
        self.assertEqual(self.client.get(reverse("almacen:apartados")).status_code, 200)
        self.assertEqual(self.client.get(reverse("operacion:ordenes_trabajo")).status_code, 200)

    def test_no_ve_compras(self):
        self.assertEqual(self.client.get(reverse("compras:ordenes")).status_code, 403)
        self.assertEqual(self.client.get(reverse("compras:solicitudes")).status_code, 403)
