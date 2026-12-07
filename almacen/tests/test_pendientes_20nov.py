"""Pendientes del 20 de noviembre, bloque 4: material no inventariado (piezas especiales) con su control simple de
cantidad por empresa, sección propia en Almacén, salidas con estado y evidencia y conversión a inventariado."""

import base64
from decimal import Decimal as D

from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import reverse
from djangom.inventario import servicios as inventario

from almacen import servicios_no_inventariado as noinv
from almacen.models import EstadoSalidaNoInv, MovimientoNoInventariado, TipoMovimientoNoInv
from almacen.servicios import almacen_de
from nucleo.tests import fabrica
from nucleo.tests.base import Base
from operacion import servicios as operacion

PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg=="
)


def foto(nombre="evidencia.png"):
    return SimpleUploadedFile(nombre, PNG, content_type="image/png")


class Base20(Base):
    def setUp(self):
        self.coe, self.cdm = fabrica.razon("COE"), fabrica.razon("CDM")
        self.dir = self.usuario("direccion", "dir@prueba.mx")
        self.cliente = fabrica.cliente("Danisco")
        self.flecha = fabrica.producto("ESP-0001", inventariable=False)


class Saldos(Base20):
    def test_entrada_salida_entrega_y_cancelacion(self):
        noinv.registrar_entrada(self.flecha, self.coe, self.dir, cantidad=10, motivo="Sobrante de OT")
        noinv.registrar_entrada(self.flecha, self.cdm, self.dir, cantidad=4)
        salida = noinv.registrar_salida(self.flecha, self.coe, self.dir, cantidad=3, cliente=self.cliente)
        s = noinv.saldo(self.flecha, self.coe)
        self.assertEqual((s.existencia, s.reservado, s.disponible), (10, 3, 7))
        self.assertEqual(salida.estado, EstadoSalidaNoInv.RESERVADO)
        noinv.avanzar(salida, self.dir)
        salida = noinv.avanzar(salida, self.dir, foto=foto())
        self.assertEqual(salida.estado, EstadoSalidaNoInv.ENTREGADO)
        self.assertTrue(salida.foto.name.startswith("no-inventariado/"))
        s = noinv.saldo(self.flecha, self.coe)
        self.assertEqual((s.existencia, s.reservado, s.disponible), (7, 0, 7))
        otra = noinv.registrar_salida(self.flecha, self.coe, self.dir, cantidad=2, motivo="Muestra")
        noinv.cancelar(otra, self.dir)
        self.assertEqual(noinv.saldo(self.flecha, self.coe).disponible, 7)
        self.assertEqual(noinv.saldo(self.flecha, self.cdm).existencia, 4)
        with self.assertRaises(ValidationError):
            noinv.avanzar(salida, self.dir)

    def test_no_sale_mas_de_lo_disponible_ni_sin_decir_para_que(self):
        noinv.registrar_entrada(self.flecha, self.coe, self.dir, cantidad=2)
        with self.assertRaisesMessage(ValidationError, "Hay 2 disponible"):
            noinv.registrar_salida(self.flecha, self.coe, self.dir, cantidad=3, motivo="x")
        with self.assertRaisesMessage(ValidationError, "Di para qué sale"):
            noinv.registrar_salida(self.flecha, self.coe, self.dir, cantidad=1)

    def test_la_salida_a_una_ot_toma_su_cliente(self):
        noinv.registrar_entrada(self.flecha, self.coe, self.dir, cantidad=2)
        ot = operacion.crear_ot(self.dir, razon_social=self.coe, datos={"cliente": self.cliente, "descripcion": "Flechas"})
        salida = noinv.registrar_salida(self.flecha, self.coe, self.dir, cantidad=1, orden_trabajo=ot)
        self.assertEqual(salida.cliente, self.cliente)

    def test_un_producto_inventariado_no_lleva_estos_movimientos(self):
        normal = fabrica.producto("SM-1")
        with self.assertRaisesMessage(ValidationError, "ya lleva inventario"):
            noinv.registrar_entrada(normal, self.coe, self.dir, cantidad=1)


class Convertir(Base20):
    def test_pasa_a_inventariado_con_su_entrada_inicial_y_cierra_lo_de_aqui(self):
        noinv.registrar_entrada(self.flecha, self.coe, self.dir, cantidad=6)
        noinv.registrar_entrada(self.flecha, self.cdm, self.dir, cantidad=1)
        noinv.convertir(self.flecha, self.coe, self.dir, cantidad=6, costo=D("150"))
        self.flecha.refresh_from_db()
        self.assertTrue(self.flecha.inventariable)
        self.assertEqual(inventario.existencia(self.flecha, almacen_de(self.coe)), 6)
        cierres = MovimientoNoInventariado.objects.filter(producto=self.flecha, tipo=TipoMovimientoNoInv.CONVERSION)
        self.assertEqual(sorted((c.razon_social.nombre_corto, c.cantidad) for c in cierres), [("CDM", 1), ("COE", 6)])
        self.assertEqual(noinv.saldo(self.flecha, self.coe).existencia, 0)

    def test_no_se_convierte_con_salidas_por_entregar_ni_sin_costo(self):
        noinv.registrar_entrada(self.flecha, self.coe, self.dir, cantidad=2)
        with self.assertRaisesMessage(ValidationError, "Captura el costo"):
            noinv.convertir(self.flecha, self.coe, self.dir, cantidad=2, costo=0)
        noinv.registrar_salida(self.flecha, self.coe, self.dir, cantidad=1, motivo="Prueba")
        with self.assertRaisesMessage(ValidationError, "salidas reservadas o pendientes"):
            noinv.convertir(self.flecha, self.coe, self.dir, cantidad=1, costo=10)
        self.flecha.refresh_from_db()
        self.assertFalse(self.flecha.inventariable)


class Pantallas(Base20):
    def test_la_lista_filtra_y_la_ficha_registra_con_evidencia(self):
        otra = fabrica.producto("ESP-0002", inventariable=False)
        noinv.registrar_entrada(self.flecha, self.coe, self.dir, cantidad=5)
        self.client.force_login(self.usuario("almacen", "alm@prueba.mx"))
        lista = self.client.get(reverse("almacen:no_inventariado"), {"estado": "con_existencia"})
        self.assertContains(lista, "ESP-0001")
        self.assertNotContains(lista, otra.codigo)
        self.assertContains(self.client.get(reverse("almacen:no_inventariado"), {"q": "0002"}), otra.codigo)
        url = reverse("almacen:no_inventariado_salida", args=[self.flecha.pk])
        r = self.client.post(url, {"salida-cantidad": "2", "salida-motivo": "Para muestra", "salida-foto": foto()}, follow=True)
        self.assertContains(r, "Se reservó la salida")
        salida = MovimientoNoInventariado.objects.get(tipo=TipoMovimientoNoInv.SALIDA)
        self.assertTrue(salida.foto)
        detalle = self.client.get(reverse("almacen:no_inventariado_detalle", args=[self.flecha.pk]))
        self.assertContains(detalle, "Pasar a pendiente de entrega")
        self.assertContains(detalle, "Para muestra")
        self.assertEqual(self.client.get(salida.foto.url).status_code, 200)

    def test_un_folio_de_ot_que_no_existe_se_avisa(self):
        noinv.registrar_entrada(self.flecha, self.coe, self.dir, cantidad=5)
        self.client.force_login(self.dir)
        url = reverse("almacen:no_inventariado_salida", args=[self.flecha.pk])
        r = self.client.post(url, {"salida-cantidad": "1", "salida-orden_trabajo": "COE-OT-9999"}, follow=True)
        self.assertContains(r, "No hay una orden de trabajo COE-OT-9999.")
        self.assertFalse(MovimientoNoInventariado.objects.filter(tipo=TipoMovimientoNoInv.SALIDA).exists())

    def test_convertir_desde_la_ficha_lleva_al_kardex(self):
        noinv.registrar_entrada(self.flecha, self.coe, self.dir, cantidad=3)
        self.client.force_login(self.dir)
        r = self.client.post(reverse("almacen:no_inventariado_convertir", args=[self.flecha.pk]),
                             {"cantidad": "3", "costo": "99"})  # fmt: skip
        self.assertRedirects(r, reverse("almacen:producto_kardex", args=[self.flecha.pk]), fetch_redirect_response=False)
        self.assertEqual(inventario.existencia(self.flecha, almacen_de(self.coe)), 3)

    def test_ventas_ve_pero_no_registra_y_el_menu_la_lleva(self):
        self.client.force_login(self.usuario("ventas", "vende@prueba.mx"))
        self.assertEqual(self.client.get(reverse("almacen:no_inventariado")).status_code, 200)
        url = reverse("almacen:no_inventariado_entrada", args=[self.flecha.pk])
        self.assertEqual(self.client.post(url, {"entrada-cantidad": "1"}).status_code, 403)
        self.client.force_login(self.dir)
        self.assertContains(self.client.get(reverse("almacen:inventario")), reverse("almacen:no_inventariado"))

    def test_con_todas_se_ve_el_desglose_y_lo_apartado_de_todas_las_empresas(self):
        from nucleo.models import FichaUsuario

        noinv.registrar_entrada(self.flecha, self.coe, self.dir, cantidad=5)
        noinv.registrar_entrada(self.flecha, self.cdm, self.dir, cantidad=4)
        noinv.registrar_salida(self.flecha, self.coe, self.dir, cantidad=2, motivo="Apartado COE")
        noinv.registrar_salida(self.flecha, self.cdm, self.dir, cantidad=1, motivo="Apartado CDM")
        lista, detalle = reverse("almacen:no_inventariado"), reverse("almacen:no_inventariado_detalle", args=[self.flecha.pk])
        for rol in ("direccion", "administracion"):
            self.client.force_login(self.dir if rol == "direccion" else self.usuario(rol, "adm@prueba.mx"))
            r = self.client.get(lista)
            self.assertContains(r, "Apartado por entregar")
            self.assertContains(r, "Apartado COE")
            self.assertContains(r, "Apartado CDM")
            self.assertContains(r, "COE: 5 (2 por entregar)")
            self.assertContains(r, "CDM: 4 (1 por entregar)")
            self.assertContains(self.client.get(detalle), "Por empresa")
        # Una cuenta con solo CDM asignada no ve lo de COE ni el desglose.
        cuenta = self.usuario("almacen", "alm-cdm@prueba.mx")
        ficha, _ = FichaUsuario.objects.get_or_create(usuario=cuenta)
        ficha.razones.set([self.cdm])
        self.client.force_login(cuenta)
        r = self.client.get(lista)
        self.assertContains(r, "Apartado CDM")
        self.assertNotContains(r, "Apartado COE")
        self.assertNotContains(r, "Por empresa")
        self.assertNotContains(self.client.get(detalle), "Por empresa")
