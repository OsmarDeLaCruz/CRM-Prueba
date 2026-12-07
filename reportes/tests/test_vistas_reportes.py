"""Reportes: permisos por rol, las 12 claves con datos de demo, alcance de Ventas y descargas."""

import io
from decimal import Decimal as D
from unittest import mock

from django.core.management import call_command
from django.http import HttpResponse
from django.urls import reverse
from django.utils import timezone

from nucleo.empresa import SESION_EMPRESA
from nucleo.tests import fabrica
from nucleo.tests.base import Base
from reportes.catalogo import POR_CLAVE, REPORTES


class Reportes(Base):
    @classmethod
    def setUpTestData(cls):
        call_command("sembrar_demo", stdout=io.StringIO())

    def test_indice_por_rol(self):
        self.entrar("direccion")
        r = self.client.get(reverse("reportes:inicio"))
        self.assertContains(r, "Cuentas por cobrar")
        self.entrar("ventas")
        r = self.client.get(reverse("reportes:inicio"))
        self.assertNotContains(r, "Cuentas por cobrar")
        self.assertNotContains(r, "Existencias mensual")
        self.assertEqual(self.client.get(reverse("reportes:reporte", args=["cobranza"])).status_code, 403)
        for rol in ("taller", "cliente_portal"):
            self.entrar(rol)
            self.assertIn(self.client.get(reverse("reportes:inicio")).status_code, (302, 403))

    def test_doce_claves_en_pantalla_y_excel(self):
        self.assertEqual(len(REPORTES), 12)
        self.entrar("direccion")
        for rep in REPORTES:
            url = reverse("reportes:reporte", args=[rep.clave])
            r = self.client.get(url, {"periodo": "este_anio", "clave": "X"})
            self.assertEqual(r.status_code, 200, rep.clave)
            r = self.client.get(url, {"formato": "xlsx"})
            self.assertEqual(r.status_code, 200, rep.clave)
        r = self.client.get(reverse("reportes:reporte", args=["ventas"]))
        self.assertGreater(len(r.context["filas"]), 0)

    def test_ventas_solo_lo_suyo(self):
        from django.contrib.auth import get_user_model

        vendedor = get_user_model().objects.get(email="vendedor1@demo.coebsa.mx")
        self.client.force_login(vendedor)
        r = self.client.get(reverse("reportes:reporte", args=["ventas-vendedor"]))
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.context["propias"])
        self.assertLessEqual(len(r.context["filas"]), 1)

    def test_pdf(self):
        self.entrar("direccion")
        try:
            import weasyprint  # noqa: F401
        except (ImportError, OSError):
            self.skipTest("Sin WeasyPrint")
        r = self.client.get(reverse("reportes:reporte", args=["ventas"]), {"formato": "pdf"})
        self.assertEqual(r["Content-Type"], "application/pdf")


class EmpresaActiva(Base):
    """Con COEBSA, Inventario daba $7,330,910.38 y Existencias mensual $7,334,258.38 rotulado «Todas»."""

    def setUp(self):
        self.coe, self.ifb = fabrica.razon("COE"), fabrica.razon("IFB")
        p = fabrica.producto("E2E-EXI", costo="100")
        fabrica.existencia(p, self.coe, 10, "100")
        fabrica.existencia(p, self.ifb, 3, "50")
        self.entrar("direccion")

    def activa(self, razon):
        sesion = self.client.session
        if razon is None:
            sesion.pop(SESION_EMPRESA, None)
        else:
            sesion[SESION_EMPRESA] = razon.pk
        sesion.save()

    def reporte(self, clave="existencias", **consulta):
        return self.client.get(reverse("reportes:reporte", args=[clave]), consulta)

    def total_existencias(self, **consulta):
        return self.reporte(corte=timezone.localdate().isoformat(), **consulta).context["resultado"].totales["costo_total"]

    def total_inventario(self):
        return self.client.get(reverse("almacen:inventario")).context["cifras"]["valor"]

    def test_existencias_cuadra_con_inventario_en_la_empresa_activa(self):
        self.activa(self.coe)
        self.assertEqual(self.total_inventario(), D("1000"))
        self.assertEqual(self.total_existencias(), self.total_inventario())
        self.assertContains(self.reporte(corte=timezone.localdate().isoformat()), self.coe.nombre_corto)

    def test_existencias_cuadra_con_inventario_en_todas(self):
        self.assertEqual(self.total_inventario(), D("1150"))
        self.assertEqual(self.total_existencias(), self.total_inventario())

    def test_quien_elige_todas_la_conserva(self):
        self.activa(self.coe)
        self.assertEqual(self.total_existencias(razon=""), D("1150"))
        self.assertIn("Todas las razones sociales", self.reporte(razon="").context["subtitulo"])

    def test_elegir_otra_empresa_gana_a_la_activa(self):
        self.activa(self.coe)
        self.assertEqual(self.total_existencias(razon=str(self.ifb.pk)), D("150"))

    def test_todos_los_que_filtran_por_razon_arrancan_con_la_activa(self):
        self.activa(self.ifb)
        for rep in REPORTES:
            if "razon" in rep.filtros:
                with self.subTest(rep.clave):
                    self.assertEqual(self.reporte(rep.clave).context["filtros"].razon, self.ifb)

    def test_existencias_y_kardex_ofrecen_el_filtro(self):
        for clave in ("existencias", "kardex", "cobranza"):
            self.assertIn("razon", POR_CLAVE[clave].filtros, clave)

    def test_el_excel_sale_con_la_misma_empresa(self):
        self.activa(self.coe)
        with mock.patch("reportes.vistas.respuesta_excel", return_value=HttpResponse()) as excel:
            self.reporte(corte=timezone.localdate().isoformat(), formato="xlsx")
        self.assertIn(self.coe.nombre_corto, excel.call_args.args[0].subtitulo)
