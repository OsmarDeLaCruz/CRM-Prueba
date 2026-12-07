"""Cada empresa usa solo su inventario y lo que va a un cliente sale por un solo camino: remisión, salida y firma.

Incluye el caso con el que IFB-REM-2026-0002 descontó de COEBSA: un apartado de antes de separar los almacenes, de IFB
pero con la reserva en el almacén de COEBSA."""

import base64
from datetime import timedelta
from decimal import Decimal as D

from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone
from djangom.inventario import servicios as inventario
from djangom.inventario.servicios import SinExistencia

from almacen import servicios as al
from almacen.models import Apartado, EstadoApartado, Origen
from comercial import servicios as comercial
from nucleo.tests import fabrica
from nucleo.tests.base import Base
from operacion import servicios as s
from operacion import servicios_equipos as se
from operacion.models import EstadoMaterial

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
)
PNG_URL = "data:image/png;base64," + base64.b64encode(PNG).decode()


class Datos(Base):
    def setUp(self):
        self.u = self.usuario("direccion", "dir@prueba.mx")
        self.coe, self.ifb = fabrica.razon("COE"), fabrica.razon("IFB")
        self.cliente = fabrica.cliente()
        self.p = fabrica.producto("10-1050-57", existencia=2)
        self.en_coe = al.almacen_de(self.coe)

    def existencia(self, razon=None):
        return inventario.existencia(self.p, al.almacen_de(razon or self.coe))

    def remision(self, razon=None, cantidad=1, **datos):
        return s.guardar_remision(None, self.u, razon_social=razon or self.coe,
                                  datos={"cliente": self.cliente, "tipo": "venta", **datos},
                                  partidas=[{"producto": self.p, "cantidad": cantidad, "precio_unitario": "100"}])  # fmt: skip

    def ot(self, razon):
        ot = s.crear_ot(self.u, razon_social=razon, datos={"cliente": self.cliente, "descripcion": "Armar"})
        return ot, s.agregar_material(ot, self.u, producto=self.p, cantidad=1)

    def apartado_cruzado(self, **documento):
        """De IFB pero con la reserva en COEBSA, como quedaron los de antes de separar los almacenes."""
        apartado = Apartado.objects.create(producto=self.p, almacen=self.en_coe, cantidad=D("1"), razon_social=self.ifb,
                                           **documento)  # fmt: skip
        inventario.reservar(self.p, self.en_coe, 1, referencia=apartado)
        return apartado


class CadaEmpresaSuInventario(Datos):
    def test_remision_de_ifb_sin_existencia_en_ifb_no_se_guarda(self):
        with self.assertRaises(SinExistencia):
            self.remision(self.ifb)
        self.assertEqual(self.existencia(), 2)

    def test_pantalla_avisa_cuanto_hay_en_la_empresa_del_documento(self):
        self.client.force_login(self.u)
        r = self.client.post(reverse("operacion:remision_nueva"), {
            "razon_social": self.ifb.pk, "cliente": self.cliente.pk, "fecha": timezone.localdate(), "tipo": "venta",
            "moneda": "MXN", "tipo_cambio": 1, "mostrar_precios": "on", "partidas-TOTAL_FORMS": 1,
            "partidas-INITIAL_FORMS": 0, "partidas-0-codigo": self.p.codigo, "partidas-0-cantidad": 1,
            "partidas-0-precio_unitario": 100,
        })  # fmt: skip
        self.assertContains(r, "Sin disponible suficiente: hay 0 de 10-1050-57")
        self.assertEqual(self.existencia(), 2)

    def test_ot_de_otra_empresa_no_aparta_lo_de_coebsa(self):
        _, material = self.ot(self.ifb)
        with self.assertRaises(SinExistencia):
            s.apartar_material(material, self.u)
        material.refresh_from_db()
        self.assertEqual(material.estado, EstadoMaterial.PENDIENTE)
        self.assertEqual(inventario.disponible(self.p, self.en_coe), 2)

    def test_ot_de_otra_empresa_no_surte_de_coebsa_sin_apartado(self):
        _, material = self.ot(self.ifb)
        with self.assertRaises(SinExistencia):
            s.surtir_material(material, self.u)
        self.assertEqual(self.existencia(), 2)

    def test_salida_con_apartado_en_otra_empresa_se_bloquea(self):
        fabrica.existencia(self.p, self.ifb, 1)
        rem = self.remision(self.ifb)
        al.liberar_de(self.u, "x", remision=rem)
        self.apartado_cruzado(origen=Origen.REMISION, remision=rem, partida_remision=rem.partidas.get(),
                              cliente=self.cliente)  # fmt: skip
        with self.assertRaisesMessage(ValidationError, "Cada empresa usa solo su inventario"):
            s.confirmar_salida(rem, self.u)
        rem.refresh_from_db()
        self.assertIsNone(rem.salida_confirmada_en)
        self.assertEqual(self.existencia(), 2)

    def test_factura_y_terminar_ot_tampoco_sacan_de_otra_empresa(self):
        ot, material = self.ot(self.ifb)
        apartado = self.apartado_cruzado(origen=Origen.ORDEN_TRABAJO, orden_trabajo=ot, material_ot=material)
        material.estado = EstadoMaterial.APARTADO
        material.save(update_fields=["estado"])
        with self.assertRaisesMessage(ValidationError, "Cada empresa usa solo su inventario"):
            s.surtir_material(material, self.u)
        with self.assertRaisesMessage(ValidationError, "Cada empresa usa solo su inventario"):
            al.consumir(apartado, self.u)
        self.assertEqual(self.existencia(), 2)

    def test_el_cruzado_se_puede_liberar_y_devuelve_lo_disponible(self):
        ot, material = self.ot(self.ifb)
        apartado = self.apartado_cruzado(origen=Origen.ORDEN_TRABAJO, orden_trabajo=ot, material_ot=material)
        self.assertEqual(inventario.disponible(self.p, self.en_coe), 1)
        al.liberar(apartado, self.u, "Era de otra empresa")
        self.assertEqual(inventario.disponible(self.p, self.en_coe), 2)

    def test_bandeja_marca_el_cruzado_y_solo_deja_liberarlo(self):
        ot, material = self.ot(self.ifb)
        apartado = self.apartado_cruzado(origen=Origen.ORDEN_TRABAJO, orden_trabajo=ot, material_ot=material)
        self.client.force_login(self.u)
        r = self.client.get(reverse("almacen:apartados"))
        self.assertContains(r, f"Apartado en {self.en_coe}")
        self.assertNotContains(r, reverse("almacen:apartado_entregar", args=[apartado.pk]))
        self.assertContains(r, reverse("almacen:apartado_liberar", args=[apartado.pk]))
        self.client.post(reverse("almacen:apartado_entregar", args=[apartado.pk]))
        self.assertEqual(self.existencia(), 2)

    def test_salida_sin_apartado_vigente_no_se_da_por_hecha(self):
        rem = self.remision()
        al.liberar_de(self.u, "Se liberó en la bandeja", remision=rem)
        with self.assertRaisesMessage(ValidationError, "ya no tiene material apartado"):
            s.confirmar_salida(rem, self.u)
        rem.refresh_from_db()
        self.assertIsNone(rem.salida_confirmada_en)
        with self.assertRaisesMessage(ValidationError, "ya no tiene material apartado"):
            s.facturar_remision(rem, self.u, "F-1")


class UnSoloCaminoDeSalida(Datos):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.usuario("almacen"))

    def cotizacion(self, cantidad=2):
        cot = comercial.guardar_cotizacion(None, self.u, razon_social=self.coe, datos={"cliente": self.cliente},
                                           partidas=[{"producto": self.p, "cantidad": cantidad}])  # fmt: skip
        return cot

    def entregar(self, apartado):
        return self.client.post(reverse("almacen:apartado_entregar", args=[apartado.pk]))

    def test_apartado_de_venta_no_se_entrega_sin_remision(self):
        apartado = al.apartar(self.p, 2, origen=Origen.COTIZACION, razon_social=self.coe, cotizacion=self.cotizacion(),
                              cliente=self.cliente)  # fmt: skip
        r = self.entregar(apartado)
        self.assertRedirects(r, reverse("operacion:remision_nueva") + f"?cotizacion={apartado.cotizacion_id}",
                             fetch_redirect_response=False)  # fmt: skip
        apartado.refresh_from_db()
        self.assertEqual(apartado.estado, EstadoApartado.ACTIVO)
        self.assertEqual(self.existencia(), 2)

    def test_apartado_de_remision_lleva_a_la_remision(self):
        rem = self.remision()
        apartado = rem.apartados.get()
        r = self.entregar(apartado)
        self.assertRedirects(r, reverse("operacion:remision_detalle", args=[rem.pk]), fetch_redirect_response=False)
        apartado.refresh_from_db()
        self.assertEqual(apartado.estado, EstadoApartado.ACTIVO)
        self.assertEqual(self.existencia(), 2)

    def test_material_interno_de_ot_se_entrega_y_no_sale_dos_veces(self):
        ot, material = self.ot(self.coe)
        s.apartar_material(material, self.u)
        self.entregar(material.apartados.get())
        material.refresh_from_db()
        self.assertEqual(material.estado, EstadoMaterial.SURTIDO)
        self.assertEqual(self.existencia(), 1)
        with self.assertRaises(ValidationError):
            s.surtir_material(material, self.u)
        self.assertEqual(self.existencia(), 1)

    def test_bandeja_ofrece_el_camino_de_cada_origen(self):
        ot, material = self.ot(self.coe)
        interno = s.apartar_material(material, self.u).apartados.get()
        p2 = fabrica.producto("10-1050-58", existencia=2)
        rem = s.guardar_remision(None, self.u, razon_social=self.coe, datos={"cliente": self.cliente, "tipo": "venta"},
                                 partidas=[{"producto": p2, "cantidad": 1, "precio_unitario": "100"}])  # fmt: skip
        Apartado.objects.filter(estado=EstadoApartado.ACTIVO).update(etapa="listo_envio")
        r = self.client.get(reverse("almacen:apartados"))
        self.assertContains(r, reverse("almacen:apartado_entregar", args=[interno.pk]))
        self.assertNotContains(r, reverse("almacen:apartado_entregar", args=[rem.apartados.get().pk]))
        self.assertContains(r, ">Remisión</a>")

    def test_remision_de_cotizacion_toma_lo_ya_apartado(self):
        cot = self.cotizacion()
        cot.estado = "aceptada"
        cot.save(update_fields=["estado"])
        apartado = al.apartar(self.p, 2, origen=Origen.COTIZACION, razon_social=self.coe, cotizacion=cot,
                              cliente=self.cliente)  # fmt: skip
        self.assertEqual(inventario.disponible(self.p, self.en_coe), 0)
        rem = self.remision(cantidad=1, cotizacion=cot)
        apartado.refresh_from_db()
        self.assertEqual(apartado.estado, EstadoApartado.LIBERADO)
        self.assertEqual(rem.apartados.get().cantidad, 1)
        queda = Apartado.objects.get(cotizacion=cot, origen=Origen.COTIZACION, estado=EstadoApartado.ACTIVO)
        self.assertEqual(queda.cantidad, 1)
        self.assertEqual(inventario.disponible(self.p, self.en_coe), 0)
        s.confirmar_salida(rem, self.u)
        self.assertEqual(self.existencia(), 1)

    def test_pantalla_de_remision_cuenta_lo_apartado_por_su_cotizacion(self):
        cot = self.cotizacion()
        cot.estado = "aceptada"
        cot.save(update_fields=["estado"])
        al.apartar(self.p, 2, origen=Origen.COTIZACION, razon_social=self.coe, cotizacion=cot, cliente=self.cliente)
        r = self.client.post(reverse("operacion:remision_nueva") + f"?cotizacion={cot.pk}", {
            "razon_social": self.coe.pk, "cliente": self.cliente.pk, "fecha": timezone.localdate(), "tipo": "venta",
            "moneda": "MXN", "tipo_cambio": 1, "mostrar_precios": "on", "partidas-TOTAL_FORMS": 1,
            "partidas-INITIAL_FORMS": 0, "partidas-0-codigo": self.p.codigo, "partidas-0-cantidad": 2,
            "partidas-0-precio_unitario": 100,
        })  # fmt: skip
        self.assertEqual(r.status_code, 302, getattr(r, "context", None) and r.context["form"].errors)
        self.assertEqual(cot.remisiones.get().apartados.get().cantidad, 2)


class FirmaDespuesDeLaSalida(Datos):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.u)

    def test_servidor_rechaza_firma_antes_de_la_salida(self):
        rem = self.remision()
        with self.assertRaisesMessage(ValidationError, "Confirmar salida"):
            se.firmar_remision(rem, self.u, nombre="Juan", png=PNG)
        r = self.client.post(reverse("operacion:remision_recibido", args=[rem.pk]),
                             {"recibido_por": "Juan Pérez", "firma": PNG_URL})  # fmt: skip
        self.assertEqual(r.status_code, 302)
        rem.refresh_from_db()
        self.assertFalse(rem.firma)
        self.assertEqual(rem.recibido_por, "")

    def test_detalle_antes_y_despues_de_la_salida(self):
        rem = self.remision()
        detalle = reverse("operacion:remision_detalle", args=[rem.pk])
        antes = self.client.get(detalle)
        self.assertNotContains(antes, "Guardar recepción")
        self.assertContains(antes, "Confirmar salida")
        r = self.client.post(reverse("operacion:remision_salida", args=[rem.pk]), follow=True)
        self.assertRedirects(r, detalle)
        self.assertContains(r, "Guardar recepción")
        self.assertNotContains(r, reverse("operacion:remision_salida", args=[rem.pk]))
        self.client.post(reverse("operacion:remision_recibido", args=[rem.pk]),
                         {"recibido_por": "Juan Pérez", "firma": PNG_URL})  # fmt: skip
        rem.refresh_from_db()
        self.assertTrue(rem.firma)

    def test_detalle_no_se_sirve_de_cache(self):
        rem = self.remision()
        r = self.client.get(reverse("operacion:remision_detalle", args=[rem.pk]))
        self.assertIn("no-store", r["Cache-Control"])

    def test_prestamo_vencido_sin_salida_avisa(self):
        rem = self.remision(tipo="prestamo", fecha_limite_devolucion=timezone.localdate() + timedelta(days=1))
        al.marcar_vencidos(hoy=timezone.localdate() + timedelta(days=3))
        with self.assertRaisesMessage(ValidationError, "ya no tiene material apartado"):
            s.confirmar_salida(rem, self.u)
        self.assertEqual(self.existencia(), D("2"))
