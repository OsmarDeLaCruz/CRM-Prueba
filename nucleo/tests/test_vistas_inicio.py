"""Inicio por rol, buscador global y aviso de pendientes con los datos de demo."""

import io

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.urls import reverse

from comercial.models import Cotizacion
from nucleo.empresa import SESION_EMPRESA
from nucleo.models import RazonSocial
from nucleo.tests.base import Base


class Inicio(Base):
    @classmethod
    def setUpTestData(cls):
        call_command("sembrar_demo", stdout=io.StringIO())

    def _cifras(self, r):
        return {c.titulo for c in r.context["cifras"]}

    def test_tablero_por_rol(self):
        self.entrar("direccion")
        r = self.client.get(reverse("inicio"))
        self.assertEqual(r.status_code, 200)
        self.assertTrue({"Cotizaciones por vencer", "OT atrasadas", "Solicitudes de compra por autorizar",
                         "Ventas del mes", "Préstamos vencidos"} <= self._cifras(r))  # fmt: skip
        self.assertNotContains(r, "Bienvenido al panel")
        self.entrar("taller")
        cifras = self._cifras(self.client.get(reverse("inicio")))
        self.assertIn("OT atrasadas", cifras)
        self.assertNotIn("Ventas del mes", cifras)
        self.assertNotIn("Ventas por costear", cifras)

    def test_buscador_respeta_permisos_y_empresa(self):
        cot = Cotizacion.objects.first()
        self.entrar("direccion")
        r = self.client.get(reverse("buscar"), {"q": cot.folio})
        self.assertIn("Cotizaciones", [g for g, _, _ in r.context["grupos"]])
        otra = RazonSocial.objects.exclude(pk=cot.razon_social_id).first()
        sesion = self.client.session
        sesion[SESION_EMPRESA] = otra.pk
        sesion.save()
        r = self.client.get(reverse("buscar"), {"q": cot.folio})
        self.assertNotIn(cot.folio, [t for _, _, filas in r.context["grupos"] for t, _, _ in filas])
        self.entrar("taller")
        r = self.client.get(reverse("buscar"), {"q": cot.folio})
        self.assertNotIn("Cotizaciones", [g for g, _, _ in r.context["grupos"]])
        self.client.force_login(self.usuario("cliente_portal"))
        self.assertIn(self.client.get(reverse("buscar"), {"q": "38"}).status_code, (302, 403))

    def test_ventas_solo_sus_cotizaciones(self):
        vendedor = get_user_model().objects.get(email="vendedor1@demo.coebsa.mx")
        ajena = Cotizacion.objects.exclude(venta__vendedor=vendedor).first()
        self.client.force_login(vendedor)
        r = self.client.get(reverse("buscar"), {"q": ajena.folio})
        self.assertNotIn(ajena.folio, [t for _, _, filas in r.context["grupos"] for t, _, _ in filas])

    def test_aviso(self):
        self.entrar("compras")
        r = self.client.get(reverse("avisos"))
        self.assertEqual(r.status_code, 200)
        self.assertGreaterEqual(r.context["total"], 0)
        self.entrar("direccion")
        self.assertContains(self.client.get(reverse("inicio")), 'hx-get="/avisos/"')
