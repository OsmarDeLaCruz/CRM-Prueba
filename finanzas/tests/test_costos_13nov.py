"""Acuerdos de la reunión del 13 de noviembre en costos y comisiones: corregir costos confirmados, ventas con pérdida a
revisar, filtro por mes y acceso solo para Dirección y Administración."""

from datetime import date
from decimal import Decimal as D

from django.core.exceptions import ValidationError
from django.urls import reverse
from djangom.auditoria import historial

from comercial import servicios as comercial
from finanzas import perdidas
from finanzas import servicios as s
from finanzas.models import Comision, CostoVenta, EsquemaComision, EstadoComision, EstadoRevision, Momento, TipoEsquema
from nucleo.tests import fabrica
from nucleo.tests.base import Base


class Venta(Base):
    PRECIO = 1000

    def setUp(self):
        self.coe = fabrica.razon("COE")
        self.u = self.usuario("ventas", "vende@prueba.mx")
        self.d = self.usuario("direccion", "dir@prueba.mx")
        self.p = fabrica.producto("00-1030-55", precio="1000", costo="600", existencia=5)
        self.cliente = fabrica.cliente()

    def vender(self, precio=None, cantidad=2):
        cot = comercial.guardar_cotizacion(None, self.u, razon_social=self.coe, datos={"cliente": self.cliente},
                                           partidas=[{"producto": self.p, "cantidad": cantidad,
                                                      "precio_unitario": precio or self.PRECIO}])  # fmt: skip
        cot = comercial.cambiar_estado(cot, self.u, "enviada")
        comercial.convertir(cot, self.u, oc_cliente="OC-5", acciones=[])
        return CostoVenta.objects.get(cotizacion_raiz=cot)

    def confirmar(self, costo, real="650"):
        return s.confirmar_costos(costo, self.d, {p.pk: (real, "") for p in costo.partidas.all()})

    def corregir_datos(self, costo, real, motivo="Factura del proveedor"):
        datos = {"motivo": motivo}
        for p in costo.partidas.all():
            datos[f"costo_{p.pk}"] = real
            datos[f"notas_{p.pk}"] = ""
        return datos


class CorregirCostosConfirmados(Venta):
    def setUp(self):
        super().setUp()
        EsquemaComision.objects.create(nombre="Utilidad", tipo=TipoEsquema.UTILIDAD, porcentaje_utilidad=D("10"),
                                       momento=Momento.FACTURAR)  # fmt: skip
        self.costo = self.confirmar(self.vender())

    def test_el_costo_real_y_la_utilidad_se_corrigen(self):
        self.assertEqual((self.costo.costo_real, self.costo.utilidad_real), (D("1300.00"), D("700.00")))
        costo = s.corregir_costos(self.costo, self.d, {p.pk: ("700", "Factura B-9") for p in self.costo.partidas.all()},
                                  "La factura llegó más cara")  # fmt: skip
        self.assertEqual((costo.costo_real, costo.utilidad_real), (D("1400.00"), D("600.00")))
        self.assertEqual(costo.partidas.get().notas, "Factura B-9")
        self.assertEqual(costo.estado_revision, EstadoRevision.CONFIRMADO)

    def test_deja_el_motivo_y_el_antes_y_el_despues_en_el_historial(self):
        s.corregir_costos(self.costo, self.d, {p.pk: ("700", "") for p in self.costo.partidas.all()}, "La factura llegó más cara")
        registro = historial(CostoVenta.objects.get(pk=self.costo.pk))[0]
        self.assertIn("La factura llegó más cara", registro.nota)
        self.assertIn("costo_real", registro.cambios)

    def test_la_comision_calculada_se_recalcula(self):
        self.assertEqual(Comision.objects.get().monto_comision, D("70.00"))
        s.corregir_costos(self.costo, self.d, {p.pk: ("600", "") for p in self.costo.partidas.all()}, "Costo real menor")
        comision = Comision.objects.get()
        self.assertEqual((comision.monto_comision, comision.monto_base), (D("80.00"), D("800.00")))

    def test_la_comision_ya_confirmada_no_se_toca(self):
        Comision.objects.update(estado=EstadoComision.CONFIRMADA)
        s.corregir_costos(self.costo, self.d, {p.pk: ("600", "") for p in self.costo.partidas.all()}, "Costo real menor")
        self.assertEqual(Comision.objects.get().monto_comision, D("70.00"))
        registro = historial(CostoVenta.objects.get(pk=self.costo.pk))[0]
        self.assertIn("no se recalculó", registro.nota)

    def test_pide_motivo_y_costos_validos(self):
        reales = {p.pk: ("700", "") for p in self.costo.partidas.all()}
        with self.assertRaises(ValidationError):
            s.corregir_costos(self.costo, self.d, reales, "  ")
        with self.assertRaises(ValidationError):
            s.corregir_costos(self.costo, self.d, {p.pk: ("-1", "") for p in self.costo.partidas.all()}, "Error")

    def test_antes_de_confirmar_no_hay_nada_que_corregir(self):
        otro = self.vender(precio=900)
        with self.assertRaises(ValidationError):
            s.corregir_costos(otro, self.d, {p.pk: ("700", "") for p in otro.partidas.all()}, "Motivo")

    def test_por_la_pantalla_con_el_motivo(self):
        self.client.force_login(self.d)
        r = self.client.get(reverse("finanzas:costo_detalle", args=[self.costo.pk]))
        self.assertContains(r, "Corregir costos")
        self.assertContains(r, 'name="motivo"')
        self.assertContains(r, reverse("finanzas:costo_corregir", args=[self.costo.pk]))
        r = self.client.post(reverse("finanzas:costo_corregir", args=[self.costo.pk]), self.corregir_datos(self.costo, "700"))
        self.assertRedirects(r, reverse("finanzas:costo_detalle", args=[self.costo.pk]))
        self.assertEqual(CostoVenta.objects.get(pk=self.costo.pk).costo_real, D("1400.00"))

    def test_sin_motivo_no_cambia_nada(self):
        self.client.force_login(self.d)
        self.client.post(reverse("finanzas:costo_corregir", args=[self.costo.pk]), self.corregir_datos(self.costo, "700", ""))
        self.assertEqual(CostoVenta.objects.get(pk=self.costo.pk).costo_real, D("1300.00"))

    def test_quien_no_administra_no_corrige(self):
        for rol in ("compras", "ventas", "almacen"):
            self.client.force_login(self.usuario(rol, f"{rol}-c@prueba.mx"))
            r = self.client.post(reverse("finanzas:costo_corregir", args=[self.costo.pk]), self.corregir_datos(self.costo, "1"))
            self.assertEqual(r.status_code, 403, rol)
        self.assertEqual(CostoVenta.objects.get(pk=self.costo.pk).costo_real, D("1300.00"))


class VentasConPerdida(Venta):
    def test_la_venta_con_costo_mayor_al_ingreso_sale_arriba_a_revisar(self):
        buena = self.vender(precio=1000)
        mala = self.vender(precio=50, cantidad=1)  # ingreso 50 contra costo 600
        self.client.force_login(self.d)
        r = self.client.get(reverse("finanzas:costos"))
        filas = list(r.context["pagina"])
        self.assertEqual([c.pk for c in filas], [mala.pk, buena.pk])
        self.assertTrue(filas[0].en_perdida)
        self.assertFalse(filas[1].en_perdida)
        self.assertEqual(r.context["cifras"]["con_perdida"], 1)
        self.assertContains(r, "A revisar · margen -1,100 %")
        self.assertContains(r, "Ventas con pérdida (a revisar)")

    def test_el_filtro_deja_solo_las_que_pierden(self):
        self.vender(precio=1000)
        mala = self.vender(precio=50, cantidad=1)
        self.client.force_login(self.d)
        r = self.client.get(reverse("finanzas:costos"), {"revision": "perdida"})
        self.assertEqual([c.pk for c in r.context["pagina"]], [mala.pk])

    def test_con_el_costo_real_confirmado_cuenta_el_real(self):
        costo = self.vender(precio=1000)  # costo estimado 1200 contra ingreso 2000: no pierde
        self.confirmar(costo, real="1500")  # costo real 3000 contra ingreso 2000: pierde
        self.client.force_login(self.d)
        r = self.client.get(reverse("finanzas:costos"), {"revision": "perdida"})
        self.assertEqual([c.pk for c in r.context["pagina"]], [costo.pk])


class AccesoYMes(Venta):
    def test_solo_direccion_y_administracion_ven_las_ventas_por_costear(self):
        costo = self.vender()
        for rol, codigo in (("direccion", 200), ("administracion", 200), ("compras", 403), ("ventas", 403),
                            ("almacen", 403), ("taller", 403)):
            self.client.force_login(self.usuario(rol, f"{rol}-a@prueba.mx"))
            self.assertEqual(self.client.get(reverse("finanzas:costos")).status_code, codigo, rol)
            self.assertEqual(self.client.get(reverse("finanzas:costo_detalle", args=[costo.pk])).status_code, codigo, rol)

    def test_el_filtro_por_mes_esta_en_costos_y_en_comisiones(self):
        self.client.force_login(self.d)
        r = self.client.get(reverse("finanzas:costos"))
        self.assertContains(r, "Filtrar por mes")
        con_mes = self.client.get(reverse("finanzas:costos"), {"periodo": "mes"})
        self.assertEqual(con_mes.status_code, 200)
        self.assertIsNotNone(con_mes.context["periodo"])
        self.assertContains(self.client.get(reverse("finanzas:comisiones")), "Periodo")

    def test_cobrar_tambien_pide_administracion(self):
        costo = self.vender()
        self.client.force_login(self.usuario("compras", "compras-c@prueba.mx"))
        r = self.client.post(reverse("finanzas:costo_cobro", args=[costo.pk]), {"monto": "1", "fecha": "2026-11-01",
                                                                                 "forma_pago": "03"})
        self.assertEqual(r.status_code, 403)


class ComisionesPropias(Venta):
    """Decisión del 15 nov: el vendedor solo ve sus propias comisiones, como sus ventas; nada de las de otra persona."""

    def setUp(self):
        super().setUp()
        EsquemaComision.objects.create(nombre="Utilidad", tipo=TipoEsquema.UTILIDAD, porcentaje_utilidad=D("10"),
                                       momento=Momento.FACTURAR)  # fmt: skip
        self.ajena_costo = self.confirmar(self.vender())  # la venta y la comisión son de `self.u`
        self.otro = self.usuario("ventas", "otro-vende@prueba.mx")
        self.comision = Comision.objects.get()

    def test_otro_vendedor_no_ve_la_lista_ni_la_ficha_de_la_comision_ajena(self):
        self.client.force_login(self.otro)
        r = self.client.get(reverse("finanzas:comisiones"))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(list(r.context["pagina"]), [])
        r = self.client.post(reverse("finanzas:comision_pagar", args=[self.comision.pk]))
        self.assertIn(r.status_code, (403, 404))

    def test_el_dueno_ve_la_suya(self):
        self.client.force_login(self.u)
        r = self.client.get(reverse("finanzas:comisiones"))
        self.assertEqual([c.pk for c in r.context["pagina"]], [self.comision.pk])

    def test_el_reporte_de_comisiones_tambien_queda_en_lo_propio(self):
        from types import SimpleNamespace

        from reportes.acciones import _filtros

        f, _ = _filtros(self.otro, SimpleNamespace(desde=date(2026, 11, 1), hasta=date(2026, 11, 30)), None, self.u.pk)
        self.assertEqual(f.vendedor, self.otro)


class MotivosDeLaPerdida(Venta):
    """Decisión del 16 nov: la alerta de una venta con pérdida dice por qué, con lo ya registrado."""

    def vender_equipo(self, precio, componentes, descuento=0):
        cot = comercial.guardar_cotizacion(
            None, self.u, razon_social=self.coe, datos={"cliente": self.cliente, "descuento_porcentaje": D(descuento)},
            partidas=[{"descripcion": "Equipo de bombeo", "cantidad": 1, "precio_unitario": precio, "tipo": "equipo"}])  # fmt: skip
        comercial.guardar_componentes(cot, self.u, cot.venta.partidas.get(), componentes)
        cot = comercial.cambiar_estado(cot, self.u, "enviada")
        comercial.convertir(cot, self.u, oc_cliente="OC-9", acciones=[])
        return CostoVenta.objects.get(cotizacion_raiz=cot)

    def test_costo_del_producto_mayor_al_precio(self):
        costo = self.vender(precio=50, cantidad=1)
        (m,) = perdidas.motivos(costo)
        self.assertEqual(m["clave"], "costo_catalogo")
        self.assertIn("cuesta $600.00 por unidad y se vende en $50.00", m["texto"])

    def test_costo_real_que_supero_al_estimado(self):
        costo = self.vender(precio=700, cantidad=1)  # estimado 600: gana; el real de 800 lo vuelve pérdida
        self.confirmar(costo, real="800")
        costo.refresh_from_db()
        (m,) = perdidas.motivos(costo)
        self.assertEqual(m["clave"], "real_mayor")
        self.assertIn("El costo real ($800.00) superó al estimado con que se cotizó ($600.00)", m["texto"])

    def test_componente_posiblemente_mal_costeado(self):
        costo = self.vender_equipo(100, [{"descripcion": "Motor 75 HP", "cantidad": D("1"), "costo_unitario": D("5000")},
                                         {"descripcion": "Cople", "cantidad": D("1"), "costo_unitario": D("20")}])  # fmt: skip
        (m,) = perdidas.motivos(costo)
        self.assertEqual(m["clave"], "componente")
        self.assertIn("componente «Motor 75 HP» por sí solo cuesta $5,000.00", m["texto"])
        self.assertEqual(m["corto"], "Partida 1: componente posiblemente mal costeado")

    def test_el_acoplamiento_que_suma_mas_que_el_precio(self):
        costo = self.vender_equipo(150, [{"descripcion": "Bomba", "cantidad": D("1"), "costo_unitario": D("100")},
                                         {"descripcion": "Motor", "cantidad": D("1"), "costo_unitario": D("100")}])  # fmt: skip
        (m,) = perdidas.motivos(costo)
        self.assertEqual(m["clave"], "acoplamiento")
        self.assertIn("el componente más caro es «Bomba» ($100.00)", m["texto"])

    def test_el_descuento_global(self):
        costo = self.vender_equipo(1000, [{"descripcion": "Bomba", "cantidad": D("1"), "costo_unitario": D("600")}],
                                   descuento=50)  # fmt: skip
        (m,) = perdidas.motivos(costo)
        self.assertEqual(m["clave"], "descuento")
        self.assertIn("el descuento global ($500.00) deja el ingreso ($500.00) por debajo del costo ($600.00)", m["texto"])

    def test_una_venta_sana_no_tiene_motivos(self):
        self.assertEqual(perdidas.motivos(self.vender()), [])

    def test_la_lista_y_el_detalle_los_muestran(self):
        costo = self.vender(precio=50, cantidad=1)
        self.client.force_login(self.d)
        r = self.client.get(reverse("finanzas:costos"))
        self.assertContains(r, "A revisar · margen -1,100 %")
        self.assertContains(r, "Partida 1: el costo del producto supera el precio")
        r = self.client.get(reverse("finanzas:costo_detalle", args=[costo.pk]))
        self.assertContains(r, "Esta venta pierde dinero.")
        self.assertContains(r, "cuesta $600.00 por unidad y se vende en $50.00")

    def test_el_detalle_de_una_venta_sana_no_dice_nada(self):
        costo = self.vender()
        self.client.force_login(self.d)
        self.assertNotContains(self.client.get(reverse("finanzas:costo_detalle", args=[costo.pk])), "pierde dinero")



class AcoplamientoPorUnidad(Venta):
    """Revisión del PR #4: las piezas del acoplamiento son por unidad de la partida (spec 1-comercial, «Costo interno
    por unidad»). Comercial y finanzas tienen que dar el mismo costo y coincidir en si la partida pierde."""

    PIEZAS = [{"descripcion": "Bomba", "cantidad": D("1"), "costo_unitario": D("600")},
              {"descripcion": "Motor", "cantidad": D("2"), "costo_unitario": D("200")}]  # fmt: skip

    def vender_cinco(self, precio):
        cot = comercial.guardar_cotizacion(
            None, self.u, razon_social=self.coe, datos={"cliente": self.cliente},
            partidas=[{"descripcion": "Equipo de bombeo", "cantidad": 5, "precio_unitario": precio, "tipo": "equipo"}])  # fmt: skip
        comercial.guardar_componentes(cot, self.u, cot.venta.partidas.get(), self.PIEZAS)
        bajo_costo = comercial.partidas_bajo_costo(cot)
        cot = comercial.cambiar_estado(cot, self.u, "enviada")
        comercial.convertir(cot, self.u, oc_cliente="OC-7", acciones=[])
        return bajo_costo, CostoVenta.objects.get(cotizacion_raiz=cot)

    def test_precio_sobre_el_costo_por_unidad_no_alerta_en_ningun_lado(self):
        bajo_costo, costo = self.vender_cinco(1200)
        self.assertEqual(costo.partidas.get().costo_estimado_unitario, D("1000"))
        self.assertEqual(costo.costo_estimado, D("5000"))
        self.assertEqual(bajo_costo, [])
        self.assertEqual(perdidas.motivos(costo), [])

    def test_precio_bajo_el_costo_por_unidad_alerta_en_los_dos(self):
        bajo_costo, costo = self.vender_cinco(900)
        self.assertEqual([(n, precio, c) for n, _, precio, c in bajo_costo], [(1, D("900"), D("1000"))])
        self.assertEqual(costo.partidas.get().costo_estimado_unitario, D("1000"))
        self.assertGreater(costo.costo_estimado, costo.ingreso)
        (m,) = perdidas.motivos(costo)
        self.assertEqual(m["clave"], "acoplamiento")
        self.assertIn("cuesta $1,000.00 por unidad y se vende en $900.00", m["texto"])
        self.assertIn("el componente más caro es «Bomba» ($600.00)", m["texto"])
