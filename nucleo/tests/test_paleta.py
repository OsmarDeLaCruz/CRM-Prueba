"""Fuentes de la paleta (nucleo.paleta): cada una se oculta sin su módulo y no enseña lo que la lista de su pantalla
tampoco enseña (empresa activa, «solo lo propio» de Ventas)."""

import io

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.urls import reverse
from djangom.embudo.models import Oportunidad

from comercial.models import Cotizacion
from nucleo import paleta as fuentes
from nucleo.empresa import SESION_EMPRESA
from nucleo.models import RazonSocial
from nucleo.tests.base import Base
from operacion.models import OrdenTrabajo


class Paleta(Base):
    @classmethod
    def setUpTestData(cls):
        call_command("sembrar_demo", stdout=io.StringIO())

    def buscar(self, q) -> dict[str, list[str]]:
        respuesta = self.client.get(reverse("djangom_paleta:buscar"), {"q": q})
        self.assertEqual(respuesta.status_code, 200)
        return {g["clave"]: [r["titulo"] for r in g["resultados"]] for g in respuesta.json()["grupos"]}

    def test_todas_registradas_con_permiso(self):
        from djangom import paleta

        registradas = {f.clave: f for f in paleta.fuentes()}
        for clave, _, _, _, modulo in fuentes.FUENTES:
            with self.subTest(clave):
                self.assertEqual(registradas[clave].permiso, f"{modulo}.ver")

    def test_direccion_encuentra_cada_tipo(self):
        self.entrar("direccion")
        cot = Cotizacion.objects.select_related("venta__cliente").first()
        self.assertIn(cot.folio, self.buscar(cot.folio)["cotizaciones"])
        self.assertIn(cot.venta.cliente.nombre, self.buscar(cot.venta.cliente.nombre[:12])["clientes"])
        ot = OrdenTrabajo.objects.first()
        self.assertIn(ot.folio, self.buscar(ot.folio)["ordenes_trabajo"])

    def test_sin_permiso_no_ve_la_fuente(self):
        cot = Cotizacion.objects.first()
        self.entrar("taller")  # sin cotizaciones ni clientes
        grupos = self.buscar(cot.folio)
        self.assertNotIn("cotizaciones", grupos)
        self.assertNotIn("clientes", self.buscar(cot.venta.cliente.nombre[:12]))
        self.client.force_login(self.usuario("cliente_portal"))
        self.assertEqual(self.buscar(cot.folio), {})

    def test_ventas_no_ve_lo_ajeno(self):
        vendedor = get_user_model().objects.get(email="vendedor1@demo.coebsa.mx")
        self.client.force_login(vendedor)
        ajena = Cotizacion.objects.exclude(venta__vendedor=vendedor).first()
        self.assertNotIn(ajena.folio, self.buscar(ajena.folio).get("cotizaciones", []))
        propia = Cotizacion.objects.filter(venta__vendedor=vendedor).first()
        self.assertIn(propia.folio, self.buscar(propia.folio)["cotizaciones"])
        otra = Oportunidad.objects.exclude(responsable=vendedor).first()
        respuesta = self.client.get(reverse("djangom_paleta:buscar"), {"q": otra.titulo}).json()
        urls = [r["url"] for g in respuesta["grupos"] for r in g["resultados"]]
        self.assertNotIn(reverse("comercial:oportunidad_detalle", args=[otra.pk]), urls)
        mia = Oportunidad.objects.filter(responsable=vendedor).first()
        respuesta = self.client.get(reverse("djangom_paleta:buscar"), {"q": mia.titulo}).json()
        urls = [r["url"] for g in respuesta["grupos"] for r in g["resultados"]]
        self.assertIn(reverse("comercial:oportunidad_detalle", args=[mia.pk]), urls)

    def test_empresa_activa(self):
        self.entrar("direccion")
        ot = OrdenTrabajo.objects.first()
        sesion = self.client.session
        sesion[SESION_EMPRESA] = RazonSocial.objects.exclude(pk=ot.razon_social_id).first().pk
        sesion.save()
        self.assertNotIn(ot.folio, self.buscar(ot.folio).get("ordenes_trabajo", []))
