"""Acuerdos de la reunión del 13 de noviembre en órdenes de trabajo: quien no ve clientes (Taller, Almacén) ve la referencia
de la orden y al vendedor, no al cliente final."""

from django.contrib.auth import get_user_model
from django.urls import reverse

from nucleo.tests import fabrica
from nucleo.tests.base import Base
from operacion import servicios as s
from operacion.models import OrdenTrabajo

CLIENTE = "Tequilera Centinela"
OC = "OC-CENTINELA-77"
REFERENCIA = "Pedido 4821 IFB"


class OtSinElCliente(Base):
    def setUp(self):
        self.coe = fabrica.razon("COE")
        self.dir = self.usuario("direccion", "dir@prueba.mx")
        self.vendedor = self.usuario("ventas", "vende@prueba.mx")
        self.vendedor.first_name = "Mario Ramírez"
        self.vendedor.save()
        self.ot = s.crear_ot(self.dir, razon_social=self.coe,
                             datos={"cliente": fabrica.cliente(CLIENTE), "descripcion": "Ensamble Goulds 3196",
                                    "oc_cliente": OC, "referencia": REFERENCIA, "vendedor": self.vendedor},
                             equipos=[{"bomba": "Goulds 3196 3x4-10", "cantidad": 2}])  # fmt: skip

    def ven(self, rol, nombre, **consulta):
        cuenta = get_user_model().objects.filter(username=f"{rol}-ot@prueba.mx").first()
        self.client.force_login(cuenta or self.usuario(rol, f"{rol}-ot@prueba.mx"))
        r = self.client.get(reverse(nombre, args=[self.ot.pk] if "detalle" in nombre else []), consulta)
        self.assertEqual(r.status_code, 200)
        return r

    def test_taller_y_almacen_ven_la_referencia_y_al_vendedor_en_el_detalle(self):
        for rol in ("taller", "almacen"):
            r = self.ven(rol, "operacion:ot_detalle")
            for oculto in (CLIENTE, OC):
                self.assertNotContains(r, oculto, msg_prefix=rol)
            self.assertContains(r, REFERENCIA, msg_prefix=rol)
            self.assertContains(r, "Mario Ramírez", msg_prefix=rol)

    def test_en_el_listado_la_columna_es_la_referencia(self):
        for rol in ("taller", "almacen"):
            r = self.ven(rol, "operacion:ordenes_trabajo", lista=1, q="")
            self.assertNotContains(r, CLIENTE, msg_prefix=rol)
            self.assertContains(r, REFERENCIA, msg_prefix=rol)
            self.assertContains(r, '<th scope="col">Referencia</th>', msg_prefix=rol)

    def test_sin_referencia_se_muestra_el_folio(self):
        OrdenTrabajo.objects.filter(pk=self.ot.pk).update(referencia="")
        r = self.ven("almacen", "operacion:ordenes_trabajo", q="")
        self.assertNotContains(r, CLIENTE)
        self.assertContains(r, 'data-etiqueta="Referencia"')

    def test_el_tablero_del_taller_no_trae_al_cliente(self):
        r = self.ven("taller", "operacion:ot_taller")
        self.assertNotContains(r, CLIENTE)
        self.assertContains(r, REFERENCIA)

    def test_no_se_puede_buscar_por_el_cliente_ni_su_orden_de_compra(self):
        for rol in ("taller", "almacen"):
            for texto in ("Tequilera", OC):
                r = self.ven(rol, "operacion:ordenes_trabajo", q=texto)
                self.assertEqual(len(r.context["ordenes"]), 0, f"{rol} {texto}")
            self.assertEqual(len(self.ven(rol, "operacion:ordenes_trabajo", q="Pedido 4821").context["ordenes"]), 1)

    def test_tampoco_filtra_por_cliente(self):
        r = self.ven("almacen", "operacion:ordenes_trabajo", cliente=self.ot.cliente_id + 999)
        self.assertEqual(len(r.context["ordenes"]), 1)

    def test_quien_ve_clientes_sigue_viendo_todo(self):
        self.client.force_login(self.dir)
        r = self.client.get(reverse("operacion:ot_detalle", args=[self.ot.pk]))
        self.assertContains(r, CLIENTE)
        self.assertContains(r, OC)
        lista = self.client.get(reverse("operacion:ordenes_trabajo"), {"q": "Tequilera"})
        self.assertEqual(len(lista.context["ordenes"]), 1)

    def test_el_pdf_para_taller_trae_la_referencia(self):
        self.client.force_login(self.usuario("taller"))
        r = self.client.get(reverse("operacion:ot_pdf", args=[self.ot.pk]), {"html": 1})
        self.assertContains(r, REFERENCIA)
        self.assertNotContains(r, CLIENTE)

    def test_la_referencia_se_captura_a_mano_en_la_orden(self):
        self.client.force_login(self.dir)
        r = self.client.get(reverse("operacion:ot_editar", args=[self.ot.pk]))
        self.assertIn("referencia", r.context["form"].fields)
