"""Pantallas de referencia de djangom.comisiones: filtros, alcance, formularios y Excel."""

import io
from datetime import date

from django.urls import reverse
from openpyxl import load_workbook

from djangom.comisiones import servicios
from djangom.comisiones.models import Comision, PeriodoComision, ReglaComision
from tests.comisiones_base import ENERO, Base, D


def url(nombre, *args):
    return reverse(f"djangom_comisiones:{nombre}", args=args)


class VistasBase(Base):
    def setUp(self):
        super().setUp()
        self.regla()
        self.base("a")
        self.base("b", persona=self.beto)
        self.calcular()
        self.propia = Comision.objects.get(clave="a")
        self.ajena = Comision.objects.get(clave="b")


class ListaTests(VistasBase):
    def test_quien_administra_ve_todo_y_totales(self):
        self.client.force_login(self.jefa)
        r = self.client.get(url("lista"), {"mes": "2025-01"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.context["totales"]["neto"], D("200.00"))
        self.assertContains(r, "Ana Dos")
        self.assertContains(r, "Beto Tres")
        self.assertContains(r, 'name="ids"')

    def test_el_comisionista_solo_lo_suyo(self):
        self.client.force_login(self.ana)
        r = self.client.get(url("lista"), {"mes": "2025-01", "comisionista": self.beto.pk})
        self.assertNotContains(r, "Beto Tres")
        r = self.client.get(url("lista"), {"mes": "2025-01"})
        self.assertContains(r, "Ana Dos")
        self.assertNotContains(r, "Beto Tres")
        self.assertNotContains(r, 'name="ids"')
        self.assertEqual(r.context["totales"]["neto"], D("100.00"))

    def test_por_rango_y_sumar_por_mes(self):
        self.client.force_login(self.jefa)
        r = self.client.get(url("lista"), {"desde": "2025-01-01", "hasta": "2025-02-28", "agrupar": "mes"})
        self.assertEqual([f["texto"] for f in r.context["agrupados"]], ["enero 2025"])
        r = self.client.get(url("lista"), {"desde": "2025-02-01", "hasta": "2025-02-28"})
        self.assertContains(r, "Sin comisiones")

    def test_sin_permiso_no_entra(self):
        self.client.force_login(self.sin_rol)
        self.assertEqual(self.client.get(url("lista")).status_code, 403)


class AlcanceTests(VistasBase):
    def test_lo_ajeno_da_404(self):
        self.client.force_login(self.ana)
        self.assertEqual(self.client.get(url("detalle", self.propia.pk)).status_code, 200)
        self.assertEqual(self.client.get(url("detalle", self.ajena.pk)).status_code, 404)

    def test_el_excel_trae_solo_lo_suyo(self):
        self.client.force_login(self.ana)
        r = self.client.get(url("exportar"), {"mes": "2025-01"})
        self.assertEqual(r.status_code, 200)
        libro = load_workbook(io.BytesIO(r.content))
        texto = " ".join(str(c.value) for fila in libro.active.iter_rows() for c in fila if c.value is not None)
        self.assertIn("Ana Dos", texto)
        self.assertNotIn("Beto Tres", texto)

    def test_el_comisionista_no_administra(self):
        self.client.force_login(self.ana)
        for nombre, args, datos in (
            ("reglas", (), None),
            ("regla_nueva", (), None),
            ("ajuste_nuevo", (), None),
            ("calcular", (), {"mes": "2025-01"}),
            ("cerrar", (), {"mes": "2025-01"}),
            ("marcar_pagadas", (), {"ids": [self.propia.pk], "referencia": "P"}),
            ("desmarcar", (self.propia.pk,), {"motivo": "x"}),
        ):
            with self.subTest(nombre):
                r = self.client.post(url(nombre, *args), datos) if datos else self.client.get(url(nombre, *args))
                self.assertEqual(r.status_code, 403)
        self.assertEqual(PeriodoComision.objects.get(mes=ENERO).estado, "abierto")


class EscrituraTests(VistasBase):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.jefa)

    def test_calcular_cerrar_marcar_desmarcar_y_reabrir(self):
        r = self.client.post(url("calcular"), {"mes": "2025-01"})
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.client.post(url("cerrar"), {"mes": "2025-01"}).status_code, 302)
        self.assertEqual(PeriodoComision.objects.get(mes=ENERO).estado, "cerrado")
        self.assertContains(self.client.get(url("periodos")), "Reabrir")
        r = self.client.post(url("marcar_pagadas"), {"ids": [self.propia.pk], "referencia": "PAG-9"})
        self.assertEqual(r.status_code, 302)
        self.propia.refresh_from_db()
        self.assertEqual(self.propia.referencia_pago, "PAG-9")
        self.assertContains(self.client.get(url("detalle", self.propia.pk)), "PAG-9")
        self.client.post(url("revertir_pago", self.propia.pk), {"motivo": "Se marcó mal"})
        self.propia.refresh_from_db()
        self.assertIsNone(self.propia.pagada_el)
        self.client.post(url("reabrir"), {"mes": "2025-01", "motivo": "Revisión"})
        self.assertEqual(PeriodoComision.objects.get(mes=ENERO).estado, "abierto")

    def test_marcar_de_mes_abierto_vuelve_como_aviso(self):
        r = self.client.post(url("marcar_pagadas"), {"ids": [self.propia.pk], "referencia": "PAG-9"})
        self.assertEqual(r.status_code, 302)
        self.propia.refresh_from_db()
        self.assertIsNone(self.propia.pagada_el)

    def test_ajuste_y_revertir(self):
        self.assertEqual(self.client.get(url("ajuste_nuevo")).status_code, 200)
        r = self.client.post(url("ajuste_nuevo"), {"comisionista": self.ana.pk, "mes": "2025-01", "monto": "5",
                                                   "motivo": "Bono"})  # fmt: skip
        self.assertEqual(r.status_code, 302)
        ajuste = Comision.objects.get(tipo="ajuste")
        self.assertContains(self.client.get(url("detalle", ajuste.pk)), "Revertir este ajuste")
        self.client.post(url("ajuste_revertir", ajuste.pk), {"motivo": "Error"})
        self.assertEqual(self.neto(comisionista=self.ana), D("100.00"))

    def test_ajuste_en_mes_cerrado_muestra_el_error_en_el_formulario(self):
        servicios.cerrar_periodo(date(2025, 2, 1), self.jefa)
        r = self.client.post(url("ajuste_nuevo"), {"comisionista": self.ana.pk, "mes": "2025-02", "monto": "5",
                                                   "motivo": "Bono"})  # fmt: skip
        self.assertEqual(r.status_code, 422)
        self.assertContains(r, "cerrado", status_code=422)

    def test_regla_alta_edicion_y_borrado(self):
        self.assertEqual(self.client.get(url("regla_nueva")).status_code, 200)
        r = self.client.post(url("regla_nueva"), {
            "nombre": "De Ana", "comisionista": self.ana.pk, "modo": "monto", "monto": "25", "vigente_desde": "2024-01-01",
        })  # fmt: skip
        self.assertEqual(r.status_code, 302)
        regla = ReglaComision.objects.get(nombre="De Ana")
        self.assertEqual((regla.comisionista, regla.monto), (self.ana, D("25.00")))
        self.assertContains(self.client.get(url("reglas")), "De Ana")
        self.assertContains(self.client.get(url("regla_editar", regla.pk)), "De Ana")
        r = self.client.post(url("regla_editar", regla.pk), {
            "nombre": "De Ana 2", "fuente": "prueba", "modo": "porcentaje", "porcentaje": "3",
            "vigente_desde": "2024-01-01",
        })  # fmt: skip
        self.assertEqual(r.status_code, 302)
        regla.refresh_from_db()
        self.assertEqual((regla.nombre, regla.comisionista, regla.porcentaje, regla.monto), ("De Ana 2", None, D("3"), None))
        self.client.post(url("regla_eliminar", regla.pk))
        self.assertFalse(ReglaComision.objects.filter(pk=regla.pk).exists())

    def test_regla_encimada_regresa_al_formulario(self):
        r = self.client.post(url("regla_nueva"), {"nombre": "Otra", "modo": "porcentaje", "porcentaje": "3",
                                                  "vigente_desde": "2024-01-01"})  # fmt: skip
        self.assertEqual(r.status_code, 422)
        self.assertContains(r, "Se encima", status_code=422)
