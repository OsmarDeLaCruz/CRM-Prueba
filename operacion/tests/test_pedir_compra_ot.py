"""Pedir compra desde la OT: quien no puede abrir la solicitud vuelve a la OT con el aviso, no a «Sin acceso»."""

from django.contrib.messages import get_messages
from django.urls import reverse

from abasto.models import SolicitudCompra
from nucleo.tests import fabrica
from nucleo.tests.base import Base
from operacion import servicios as s
from operacion import servicios_faltantes


class PedirSinVerSolicitudes(Base):
    def setUp(self):
        self.coe = fabrica.razon("COE")
        self.taller = self.usuario("taller", "taller@prueba.mx")
        self.dir = self.usuario("direccion", "dir@prueba.mx")
        self.ot = s.crear_ot(self.dir, razon_social=self.coe, datos={"cliente": fabrica.cliente(), "descripcion": "x"})
        self.material = s.agregar_material(self.ot, self.dir, cantidad=1, descripcion="Cople")
        self.url_ot = reverse("operacion:ot_detalle", args=[self.ot.pk])

    def pedir(self, usuario):
        self.client.force_login(usuario)
        return self.client.post(reverse("operacion:ot_compra", args=[self.ot.pk]))

    def test_taller_vuelve_a_la_ot_con_exito(self):
        r = self.pedir(self.taller)
        solicitud = SolicitudCompra.objects.get()
        self.assertRedirects(r, self.url_ot, fetch_redirect_response=False)
        self.assertIn(solicitud.folio, " ".join(str(m) for m in get_messages(r.wsgi_request)))
        self.assertEqual(self.client.get(self.url_ot).status_code, 200)

    def test_quien_ve_solicitudes_sigue_yendo_a_la_ficha(self):
        r = self.pedir(self.dir)
        self.assertRedirects(r, reverse("compras:solicitud_detalle", args=[SolicitudCompra.objects.get().pk]),
                             fetch_redirect_response=False)  # fmt: skip

    def test_comprar_un_faltante_tambien_vuelve_a_la_ot(self):
        faltante = servicios_faltantes.reportar_faltante(self.ot, self.taller, [{"tipo": "otro", "descripcion": "Base", "cantidad": None}])
        self.client.force_login(self.taller)
        r = self.client.post(reverse("operacion:ot_faltante_comprar", args=[self.ot.pk, faltante.pk]))
        self.assertRedirects(r, self.url_ot, fetch_redirect_response=False)
        faltante.refresh_from_db()
        self.assertIsNotNone(faltante.solicitud_id)
