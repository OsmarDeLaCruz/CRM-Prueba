"""Acuerdo de la reunión del 6 de noviembre: la orden de trabajo impresa para el taller no lleva el nombre del cliente."""

from django.urls import reverse

from nucleo.tests import fabrica
from nucleo.tests.base import Base
from operacion import servicios as s

CLIENTE = "Tequilera Centinela"
OC = "OC-CENTINELA-77"


class PdfParaTaller(Base):
    def setUp(self):
        self.dir = self.usuario("direccion", "dir@prueba.mx")
        self.coe = fabrica.razon("COE")
        self.ot = s.crear_ot(self.dir, razon_social=self.coe,
                             datos={"cliente": fabrica.cliente(CLIENTE), "descripcion": "Ensamble Goulds 3196",
                                    "oc_cliente": OC},
                             equipos=[{"bomba": "Goulds 3196 3x4-10", "cantidad": 2}])  # fmt: skip

    def html(self, **consulta):
        r = self.client.get(reverse("operacion:ot_pdf", args=[self.ot.pk]), {"html": 1, **consulta})
        self.assertEqual(r.status_code, 200)
        return r

    def test_taller_nunca_recibe_al_cliente(self):
        self.client.force_login(self.usuario("taller"))
        for consulta in ({}, {"taller": 1}):
            r = self.html(**consulta)
            self.assertNotContains(r, CLIENTE)
            self.assertNotContains(r, OC)
            # Lo que el taller necesita sigue en la hoja.
            self.assertContains(r, self.ot.folio)
            self.assertContains(r, "Goulds 3196 3x4-10")
            self.assertContains(r, "Ensamble Goulds 3196")

    def test_quien_ve_clientes_tiene_las_dos_hojas(self):
        self.client.force_login(self.dir)
        completa = self.html()
        self.assertContains(completa, CLIENTE)
        self.assertContains(completa, OC)
        para_taller = self.html(taller=1)
        self.assertNotContains(para_taller, CLIENTE)
        self.assertNotContains(para_taller, OC)
        r = self.client.get(reverse("operacion:ot_detalle", args=[self.ot.pk]))
        self.assertContains(r, "PDF para taller")
        self.assertContains(r, reverse("operacion:ot_pdf", args=[self.ot.pk]) + "?taller=1")

    def test_taller_no_ve_un_segundo_boton(self):
        self.client.force_login(self.usuario("taller"))
        r = self.client.get(reverse("operacion:ot_detalle", args=[self.ot.pk]))
        self.assertNotContains(r, "PDF para taller")

    def test_el_pdf_real_tampoco_lo_trae_en_el_nombre(self):
        self.client.force_login(self.usuario("taller"))
        r = self.client.get(reverse("operacion:ot_pdf", args=[self.ot.pk]))
        if r.status_code == 200 and r["Content-Type"] == "application/pdf":
            self.assertIn("taller.pdf", r["Content-Disposition"])
            self.assertNotIn(CLIENTE, r["Content-Disposition"])
