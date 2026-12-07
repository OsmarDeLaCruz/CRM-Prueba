"""El valor del inventario es uno solo: pantalla, reporte de almacén y reporte «Existencias mensual» dan lo mismo."""

from datetime import timedelta
from decimal import Decimal as D
from types import SimpleNamespace

from django.db.models import QuerySet
from django.urls import reverse
from django.utils import timezone
from djangom.inventario import servicios as inventario
from djangom.inventario.models import Movimiento

from almacen import servicios as s
from nucleo.tests import fabrica
from nucleo.tests.base import Base
from reportes import consultas_operacion as op


class Valuacion(Base):
    def setUp(self):
        self.coe, self.ifb = fabrica.razon("COE"), fabrica.razon("IFB")
        self.almacen = s.almacen_de(self.coe)
        self.p = fabrica.producto("10-1030-55", costo="100", existencia=0)
        self.hoy = timezone.localdate()
        self.client.force_login(self.usuario("direccion"))

    def entrar(self, cantidad, costo, razon=None, atras=0):
        mov = inventario.entrada(self.p, s.almacen_de(razon or self.coe), cantidad, D(costo))
        if atras:
            # El manager de Movimiento no deja editar el libro; aquí solo se simula un movimiento de hace días.
            QuerySet(Movimiento).filter(pk=mov.pk).update(fecha=timezone.now() - timedelta(days=atras))
        return mov

    def reporte(self, corte, razon=None):
        return next(f for f in op.existencias(SimpleNamespace(corte=corte, razon=razon)).filas if f["clave"] == self.p.codigo)

    def test_pantalla_y_reportes_usan_el_promedio_no_la_ultima_entrada(self):
        self.entrar(10, "100")
        self.entrar(5, "80")
        promedio, total = D("93.3333"), D("1399.9950").quantize(D("0.01"))
        pantalla = self.client.get(reverse("almacen:inventario"))
        fila = next(p for p in pantalla.context["pagina"] if p.pk == self.p.pk)
        self.assertEqual((fila.promedio, fila.valor), (promedio, total))
        self.assertEqual(pantalla.context["cifras"]["valor"], total)
        reporte = self.reporte(self.hoy)
        self.assertEqual((reporte["costo_unitario"], reporte["costo_total"]), (promedio, total))
        almacen = s.existencias_a_fecha(self.hoy)[0]
        self.assertEqual((almacen["costo_unitario"], almacen["costo_total"]), (promedio, total))

    def test_las_exportaciones_llevan_la_misma_cifra(self):
        self.entrar(10, "100")
        self.entrar(5, "80")
        hoy = self.hoy
        for url in (reverse("almacen:inventario") + "?exportar=xlsx",
                    reverse("almacen:reporte") + f"?mes={hoy.month}&anio={hoy.year}&exportar=xlsx",
                    reverse("reportes:reporte", args=["existencias"]) + f"?corte={hoy.isoformat()}&formato=xlsx"):  # fmt: skip
            with self.subTest(url):
                r = self.client.get(url)
                self.assertEqual(r.status_code, 200)
                self.assertIn(D("93.3333"), self._celdas_numericas(r))

    @staticmethod
    def _celdas_numericas(respuesta):
        import io

        from openpyxl import load_workbook

        hoja = load_workbook(io.BytesIO(respuesta.content)).active
        return [D(str(c.value)) for fila in hoja.iter_rows() for c in fila if isinstance(c.value, (int, float))]

    def test_el_corte_pasado_calcula_el_promedio_a_esa_fecha(self):
        self.entrar(10, "100", atras=40)
        self.entrar(10, "200", atras=20)
        self.entrar(20, "300")
        corte = self.reporte(self.hoy - timedelta(days=30))
        self.assertEqual((corte["existencia"], corte["costo_unitario"], corte["costo_total"]), (10, D("100"), D("1000.00")))
        corte = self.reporte(self.hoy - timedelta(days=10))
        self.assertEqual((corte["existencia"], corte["costo_unitario"], corte["costo_total"]), (20, D("150"), D("3000.00")))
        self.assertEqual(self.reporte(self.hoy)["costo_unitario"], D("225"))

    def test_el_libro_y_el_saldo_vivo_coinciden(self):
        self.entrar(10, "100")
        inventario.salida(self.p, self.almacen, 3)
        self.entrar(4, "70")
        vivo = s._saldos_vivos([self.p], None)[self.p.pk]
        libro = s._saldos_al_corte(self.hoy, [self.p], None)[self.p.pk]
        self.assertEqual(vivo, libro)

    def test_por_empresa_y_consolidado(self):
        self.entrar(10, "100")
        self.entrar(10, "200", razon=self.ifb)
        self.assertEqual(self.reporte(self.hoy, self.coe)["costo_unitario"], D("100"))
        self.assertEqual(self.reporte(self.hoy, self.ifb)["costo_unitario"], D("200"))
        todas = self.reporte(self.hoy)
        self.assertEqual((todas["existencia"], todas["costo_unitario"], todas["costo_total"]), (20, D("150"), D("3000.00")))

    def test_el_unitario_conserva_cuatro_decimales(self):
        self.entrar(1, "10.1234")
        valuacion = s.valuar()[self.p.pk]
        self.assertEqual((valuacion.costo_unitario, valuacion.costo_total), (D("10.1234"), D("10.12")))


class RotuloDelReporte(Base):
    def test_el_rotulo_de_costo_es_solo_para_quien_ve_costos(self):
        url = reverse("almacen:reporte")
        self.entrar("direccion")
        self.assertContains(self.client.get(url), "Costo promedio ponderado")
        self.entrar("taller")
        r = self.client.get(url)
        self.assertEqual(r.status_code, 200)
        self.assertNotContains(r, "Costo promedio ponderado")
