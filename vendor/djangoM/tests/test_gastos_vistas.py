"""Pantallas de referencia de djangom.gastos: alcance con 404, flujo por formularios y Excel."""

import io

from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from openpyxl import load_workbook

from djangom.gastos import servicios
from djangom.gastos.models import CategoriaGasto, Estado, Gasto
from tests.gastos_base import UUID, Base, D, pdf, xml


def url(nombre, *args):
    return reverse(f"djangom_gastos:{nombre}", args=args)


class AlcanceTests(Base):
    def test_sin_rol_403(self):
        self.client.force_login(self.sin_rol)
        self.assertEqual(self.client.get(url("lista")).status_code, 403)

    def test_lo_ajeno_404(self):
        g = self.gasto()
        adjunto = servicios.adjuntar_comprobante(g, self.ana, pdf())
        self.client.force_login(self.beto)
        self.assertEqual(self.client.get(url("detalle", g.pk)).status_code, 404)
        self.assertEqual(self.client.get(url("editar", g.pk)).status_code, 404)
        self.assertEqual(self.client.get(url("comprobante", g.pk, adjunto.pk)).status_code, 404)
        self.assertEqual(self.client.post(url("enviar", g.pk)).status_code, 404)
        self.assertEqual(self.client.post(url("cancelar", g.pk), {"motivo": "x"}).status_code, 404)
        self.assertEqual(self.client.post(url("comprobante_quitar", g.pk, adjunto.pk)).status_code, 404)
        self.assertEqual(self.client.post(url("comprobante_subir", g.pk)).status_code, 404)

    def test_el_listado_solo_trae_lo_suyo(self):
        self.gasto(concepto="Lo de Ana")
        self.gasto(self.beto, concepto="Lo de Beto")
        self.client.force_login(self.ana)
        r = self.client.get(url("lista"))
        self.assertContains(r, "Lo de Ana")
        self.assertNotContains(r, "Lo de Beto")
        self.client.force_login(self.jefa)
        r = self.client.get(url("lista"))
        self.assertContains(r, "Lo de Ana")
        self.assertContains(r, "Lo de Beto")

    def test_aprobar_pide_administrar(self):
        g = self.enviado()
        self.client.force_login(self.ana)
        self.assertEqual(self.client.post(url("aprobar", g.pk)).status_code, 403)
        self.assertEqual(Gasto.objects.get(pk=g.pk).estado, Estado.ENVIADO)
        self.assertEqual(self.client.get(url("categorias")).status_code, 403)


class FlujoTests(Base):
    def test_alta_con_comprobante_enviar_aprobar_y_reembolsar(self):
        self.client.force_login(self.ana)
        self.assertContains(self.client.get(url("nuevo")), "Categoría")
        r = self.client.post(url("nuevo"), {
            "categoria": self.viaticos.pk, "concepto": "Taxi", "fecha": "2026-10-05", "moneda": "MXN",
            "importe": "116.00", "incluye_impuestos": "on", "forma_pago": "empleado", "comprobante": pdf(),
        })  # fmt: skip
        g = Gasto.objects.get()
        self.assertRedirects(r, url("detalle", g.pk), fetch_redirect_response=False)
        self.assertEqual((g.total, g.hecho_por), (D("116.00"), self.ana))
        r = self.client.get(url("detalle", g.pk))
        self.assertContains(r, "ticket.pdf")
        self.assertContains(r, "Enviar a aprobación")
        self.assertNotContains(r, url("aprobar", g.pk))
        self.client.post(url("enviar", g.pk))
        self.client.force_login(self.jefa)
        self.assertContains(self.client.get(url("detalle", g.pk)), url("aprobar", g.pk))
        self.client.post(url("aprobar", g.pk))
        self.client.post(url("reembolsar", g.pk), {"referencia": "SPEI 7", "forma_pago": "03", "fecha": "2026-10-06"})
        g = Gasto.objects.get()
        self.assertEqual((g.estado, g.reembolso_referencia), (Estado.REEMBOLSADO, "SPEI 7"))
        self.assertContains(self.client.get(url("detalle", g.pk)), "SPEI 7")

    def test_quien_lo_hizo_no_ve_aprobar_y_el_post_no_pasa(self):
        g = self.enviado(self.jefa)
        self.client.force_login(self.jefa)
        self.assertNotContains(self.client.get(url("detalle", g.pk)), url("aprobar", g.pk))
        self.client.post(url("aprobar", g.pk))
        self.assertEqual(Gasto.objects.get(pk=g.pk).estado, Estado.ENVIADO)

    def test_errores_de_captura_vuelven_al_formulario(self):
        self.client.force_login(self.ana)
        r = self.client.post(url("nuevo"), {"categoria": self.papeleria.pk, "moneda": "MXN", "forma_pago": "empleado"})
        self.assertEqual(r.status_code, 422)
        self.assertContains(r, "Escribe el concepto.", status_code=422)

    def test_xml_por_formulario_y_malicioso_rechazado(self):
        self.client.force_login(self.ana)
        base = {"categoria": self.papeleria.pk, "moneda": "MXN", "forma_pago": "empleado"}
        malo = SimpleUploadedFile("m.xml", xml("malicioso_xxe.xml"), content_type="text/xml")
        r = self.client.post(url("nuevo"), {**base, "xml": malo})
        self.assertEqual(r.status_code, 422)
        self.assertEqual(Gasto.objects.count(), 0)
        bueno = SimpleUploadedFile("f.xml", xml(), content_type="text/xml")
        self.client.post(url("nuevo"), {**base, "xml": bueno})
        self.assertEqual(Gasto.objects.get().uuid, UUID)
        adjunto = servicios.adjuntos.adjuntos_de(Gasto.objects.get()).get()
        r = self.client.get(url("comprobante", Gasto.objects.get().pk, adjunto.pk))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["X-Content-Type-Options"], "nosniff")

    def test_editar_comprobantes_y_cancelar(self):
        g = self.gasto()
        self.client.force_login(self.ana)
        self.assertContains(self.client.get(url("editar", g.pk)), "Taxi")
        self.client.post(url("editar", g.pk), {
            "categoria": self.papeleria.pk, "concepto": "Taxi al aeropuerto", "fecha": "2026-10-05", "moneda": "MXN",
            "importe": "58.00", "incluye_impuestos": "on", "forma_pago": "empleado",
        })  # fmt: skip
        g = Gasto.objects.get()
        self.assertEqual((g.concepto, g.total), ("Taxi al aeropuerto", D("58.00")))
        self.client.post(url("comprobante_subir", g.pk), {"archivo": pdf()})
        adjunto = servicios.adjuntos.adjuntos_de(g).get()
        self.client.post(url("comprobante_quitar", g.pk, adjunto.pk))
        self.assertFalse(servicios.adjuntos.adjuntos_de(g).exists())
        self.client.post(url("cancelar", g.pk), {"motivo": "Error"})
        self.assertEqual(Gasto.objects.get().estado, Estado.CANCELADO)

    def test_categorias(self):
        self.client.force_login(self.jefa)
        self.assertContains(self.client.get(url("categorias")), "Viáticos")
        self.client.post(url("categoria_nueva"), {"nombre": "Comidas", "tope": "300.00", "activo": "on", "orden": "1"})
        nueva = CategoriaGasto.objects.get(nombre="Comidas")
        self.assertEqual((nueva.tope, nueva.exige_comprobante), (D("300.00"), False))
        self.assertContains(self.client.get(url("categoria_editar", nueva.pk)), "Comidas")
        self.client.post(url("categoria_editar", nueva.pk), {"nombre": "Comidas", "activo": ""})
        nueva.refresh_from_db()
        self.assertEqual((nueva.tope, nueva.activo), (None, False))


class ReporteYExcelTests(Base):
    def libro(self, respuesta):
        return load_workbook(io.BytesIO(b"".join(respuesta.streaming_content) if respuesta.streaming else respuesta.content))

    def valores(self, respuesta):
        return [c.value for fila in self.libro(respuesta).active.iter_rows() for c in fila]

    def test_reporte_por_mes_o_rango(self):
        self.aprobado()
        self.client.force_login(self.jefa)
        r = self.client.get(url("reporte"), {"periodo": "mes", "mes": "2026-10", "agrupar": "persona"})
        self.assertContains(r, "Ana Uno")
        self.assertContains(r, "$116.00")
        r = self.client.get(url("reporte"), {"periodo": "rango", "desde": "2026-11-01", "hasta": "2026-11-30"})
        self.assertContains(r, "Sin gastos")

    def test_excel_del_listado_respeta_el_alcance(self):
        self.gasto(concepto="Lo de Ana")
        self.gasto(self.beto, concepto="Lo de Beto")
        self.client.force_login(self.ana)
        valores = self.valores(self.client.get(url("exportar")))
        self.assertIn("Lo de Ana", valores)
        self.assertNotIn("Lo de Beto", valores)

    def test_excel_del_reporte(self):
        self.aprobado()
        self.client.force_login(self.jefa)
        r = self.client.get(url("reporte_exportar"), {"periodo": "mes", "mes": "2026-10", "agrupar": "categoria"})
        self.assertIn("Papelería", self.valores(r))

    def test_filtros_del_listado(self):
        self.gasto(concepto="Comida")
        self.client.force_login(self.ana)
        self.assertNotContains(self.client.get(url("lista"), {"q": "zzz"}), "Comida")
        self.assertContains(self.client.get(url("lista"), {"periodo": "mes", "mes": "2026-10"}), "Comida")
        self.assertNotContains(self.client.get(url("lista"), {"periodo": "mes", "mes": "2026-09"}), "Comida")
