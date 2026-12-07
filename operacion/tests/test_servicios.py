"""OT (transiciones, cancelar, cerrar, terminar con material), actas y remisiones."""

from datetime import timedelta
from decimal import Decimal as D

from django.core.exceptions import ValidationError
from django.utils import timezone
from djangom.inventario import servicios as inventario
from djangom.inventario.models import Movimiento

from abasto import servicios as abasto
from almacen import servicios as almacen
from almacen.models import Apartado, EstadoApartado, FichaProducto, Origen
from comercial import servicios as comercial
from finanzas.models import CostoVenta
from nucleo.tests import fabrica
from nucleo.tests.base import Base
from operacion import servicios as s
from operacion.models import EstadoMaterial, EstadoOT, EstadoRemision

EO = EstadoOT


class OT(Base):
    def setUp(self):
        self.u = self.usuario("taller")
        self.coe = fabrica.razon("COE")
        self.cliente = fabrica.cliente()
        self.motor = fabrica.producto("00-5010-20", costo="3000", existencia=2)
        self.ot = s.crear_ot(self.u, razon_social=self.coe,
                             datos={"cliente": self.cliente, "descripcion": "Ensamble de bomba Goulds 3196"},
                             equipos=[{"bomba": "Goulds 3196 3x4-10", "cantidad": 2}])  # fmt: skip

    def test_exige_cliente_y_folio_por_razon(self):
        self.assertTrue(self.ot.folio.startswith("COE-OT-"))
        self.assertEqual(self.ot.cantidad, 2)
        with self.assertRaises(ValidationError):
            s.crear_ot(self.u, razon_social=self.coe, datos={"cliente": None, "descripcion": "x"})

    def test_transiciones(self):
        with self.assertRaises(ValidationError):
            s.cambiar_estado_ot(self.ot, self.u, EO.ENTREGADA)
        with self.assertRaises(ValidationError):
            s.cambiar_estado_ot(self.ot, self.u, EO.TERMINADA)
        ot = s.cambiar_estado_ot(self.ot, self.u, EO.EN_PROCESO)
        ot = s.cambiar_estado_ot(ot, self.u, EO.ESPERANDO_MATERIAL)
        ot = s.cambiar_estado_ot(ot, self.u, EO.EN_PROCESO)
        self.assertEqual(ot.estado, EO.EN_PROCESO)

    def test_cancelar_libera_apartados(self):
        material = s.agregar_material(self.ot, self.u, producto=self.motor, cantidad=2)
        s.apartar_material(material, self.u)
        self.assertEqual(inventario.disponible(self.motor), 0)
        with self.assertRaises(ValidationError):
            s.cancelar_ot(self.ot, self.u, "")
        ot = s.cancelar_ot(self.ot, self.u, "El cliente canceló el proyecto")
        self.assertEqual(ot.estado, EO.CANCELADA)
        self.assertEqual(inventario.disponible(self.motor), 2)
        material.refresh_from_db()
        self.assertEqual(material.estado, EstadoMaterial.CANCELADO)

    def test_terminar_valida_y_descarga(self):
        material = s.agregar_material(self.ot, self.u, producto=self.motor, cantidad=2)
        equipo = self.ot.equipos.get()
        s.cambiar_estado_ot(self.ot, self.u, EO.EN_PROCESO)
        with self.assertRaises(ValidationError):
            s.terminar_ot(self.ot, self.u, {equipo.pk: ["SN-1", "SN-2"]})  # material sin apartar
        s.apartar_material(material, self.u)
        with self.assertRaises(ValidationError):
            s.terminar_ot(self.ot, self.u, {equipo.pk: ["SN-1"]})  # falta una serie
        self.assertEqual(s.terminar_ot(self.ot, self.u, {equipo.pk: ["SN-1", "SN-2"]}), 1)
        self.assertEqual(inventario.existencia(self.motor), 0)
        self.ot.refresh_from_db()
        self.assertEqual(self.ot.estado, EO.TERMINADA)
        acta = equipo.actas.get()  # al terminar se generó sola, con una pieza por serie
        self.assertEqual((acta.series_bomba, acta.modelo), ("SN-1, SN-2", "Goulds 3196 3x4-10"))
        with self.assertRaisesMessage(ValidationError, "ya tiene su acta"):
            s.acta_desde_ot(self.ot, equipo, self.u)
        with self.assertRaises(ValidationError):
            s.cambiar_estado_acta(acta, self.u, "entregado")
        ot = s.cerrar_ot(self.ot, self.u)
        self.assertIsNotNone(ot.cerrada_en)

    def test_solicitar_compra_lo_que_falta(self):
        s.agregar_material(self.ot, self.u, producto=self.motor, cantidad=5)
        s.agregar_material(self.ot, self.u, descripcion="Placa de acero 1/2", cantidad=1)
        solicitud = s.solicitar_compra_ot(self.ot, self.u)
        self.assertEqual(sorted(p.cantidad for p in solicitud.partidas.all()), [D("1"), D("3")])
        self.ot.refresh_from_db()
        self.assertEqual(self.ot.estado, EO.ESPERANDO_MATERIAL)
        self.assertEqual(self.ot.semaforo()[0], "ambar")
        with self.assertRaises(ValidationError):
            s.solicitar_compra_ot(self.ot, self.u)

    def test_dos_materiales_no_cuentan_la_misma_existencia(self):
        libre = almacen.disponible(self.motor, self.ot.razon_social)
        s.agregar_material(self.ot, self.u, producto=self.motor, cantidad=libre)
        s.agregar_material(self.ot, self.u, producto=self.motor, cantidad=libre)
        solicitud = s.solicitar_compra_ot(self.ot, self.u)
        self.assertEqual([p.cantidad for p in solicitud.partidas.all()], [libre])


class QuitarMaterialYSolicitud(Base):
    def setUp(self):
        self.u = self.usuario("taller")
        self.coe = fabrica.razon("COE")
        self.ot = s.crear_ot(self.u, razon_social=self.coe,
                             datos={"cliente": fabrica.cliente(), "descripcion": "Ensamble"})  # fmt: skip
        self.libre = s.agregar_material(self.ot, self.u, descripcion="E2E componente libre", cantidad=1)

    def test_solicitud_solo_con_ese_material_se_cancela(self):
        solicitud = s.solicitar_compra_ot(self.ot, self.u)
        s.cancelar_material(self.libre, self.u, "ya no")
        solicitud.refresh_from_db()
        self.assertEqual(solicitud.estado, "cancelada")
        self.assertFalse(solicitud.partidas.exists())
        s.cancelar_material(self.libre, self.u, "ya no")  # idempotente

    def test_solicitud_con_mas_partidas_sigue_viva(self):
        otro = s.agregar_material(self.ot, self.u, descripcion="Placa", cantidad=2)
        solicitud = s.solicitar_compra_ot(self.ot, self.u)
        s.cancelar_material(self.libre, self.u, "ya no")
        solicitud.refresh_from_db()
        self.assertEqual(solicitud.estado, "pendiente")
        self.assertEqual([p.material_ot for p in solicitud.partidas.all()], [otro])

    def test_material_ya_ordenado_rechaza_el_quitar(self):
        solicitud = s.solicitar_compra_ot(self.ot, self.u)
        abasto.cambiar_estado_solicitud(solicitud, self.u, "autorizada")
        abasto.oc_desde_solicitudes(self.u, razon_social=self.coe, proveedor=fabrica.proveedor(),
                                    solicitudes=[solicitud])  # fmt: skip
        with self.assertRaisesMessage(ValidationError, "avisa a Compras"):
            s.cancelar_material(self.libre, self.u, "ya no")
        self.libre.refresh_from_db()
        self.assertEqual(self.libre.estado, EstadoMaterial.REQUIERE_COMPRA)
        solicitud.refresh_from_db()
        self.assertEqual(solicitud.estado, "en_compra")

    def test_cancelar_la_ot_despues_de_quitar_no_truena(self):
        s.solicitar_compra_ot(self.ot, self.u)
        s.cancelar_material(self.libre, self.u, "ya no")
        s.cancelar_ot(self.ot, self.u, "cierre")


class Remisiones(Base):
    def setUp(self):
        self.u = self.usuario("almacen")
        self.coe, self.cdm = fabrica.razon("COE"), fabrica.razon("CDM")
        self.cliente = fabrica.cliente()
        self.diafragma = fabrica.producto("00-7001-01", precio="1500", costo="900", existencia=3)

    def remision(self, tipo="venta", cantidad=2, razon=None, **extra):
        datos = {"cliente": self.cliente, "tipo": tipo, **extra}
        if tipo in ("prestamo", "prueba"):
            datos.setdefault("fecha_limite_devolucion", timezone.localdate() + timedelta(days=15))
        return s.guardar_remision(None, self.u, razon_social=razon or self.coe, datos=datos,
                                  partidas=[{"producto": self.diafragma, "cantidad": cantidad,
                                             "precio_unitario": "1500"}])  # fmt: skip

    def test_folio_por_razon_y_montos(self):
        fabrica.existencia(self.diafragma, self.cdm, 1, "900")  # CDM Pumps saca de su propio almacén
        a, b = self.remision(cantidad=1), self.remision(cantidad=1, razon=self.cdm)
        self.assertNotEqual(a.folio, b.folio)
        self.assertTrue(b.folio.startswith("CDM-REM-"))
        self.assertEqual((a.subtotal, a.iva, a.total), (D("1500.00"), D("240.00"), D("1740.00")))

    def test_sin_disponible_no_se_guarda(self):
        with self.assertRaises(ValidationError):
            self.remision(cantidad=4)

    def test_cancelar_libera(self):
        rem = self.remision()
        rem = s.cancelar_remision(rem, self.u, "Error de captura")
        self.assertEqual(rem.estado, EstadoRemision.CANCELADA)
        self.assertEqual(inventario.disponible(self.diafragma), 3)

    def test_prestamo_devuelto(self):
        rem = self.remision("prestamo")
        with self.assertRaises(ValidationError):
            s.devolver_remision(rem, self.u, {rem.partidas.get().pk: 1})
        s.confirmar_salida(rem, self.u)
        self.assertEqual(inventario.existencia(self.diafragma), 1)
        partida = rem.partidas.get()
        s.devolver_remision(rem, self.u, {partida.pk: 1})
        rem = s.devolver_remision(rem, self.u, {partida.pk: 1})
        self.assertEqual(rem.estado, EstadoRemision.DEVUELTA)
        self.assertEqual(inventario.existencia(self.diafragma), 3)

    def _prestamo_sin_rastro_de_la_salida(self):
        rem = self.remision("prestamo")
        s.confirmar_salida(rem, self.u)
        partida = rem.partidas.get()
        Apartado.objects.filter(partida_remision=partida).update(partida_remision=None)
        self.diafragma.costo = D("0")
        self.diafragma.save(update_fields=["costo"])
        return rem, partida

    def test_devolucion_sin_salida_toma_el_ultimo_costo_de_la_ficha(self):
        rem, partida = self._prestamo_sin_rastro_de_la_salida()
        FichaProducto.objects.update_or_create(producto=self.diafragma, defaults={"costo_ultimo": D("250")})
        s.devolver_remision(rem, self.u, {partida.pk: 1})
        self.assertEqual(Movimiento.objects.order_by("-pk").first().costo_unitario, D("250"))

    def test_devolucion_sin_salida_ni_costo_conocido_no_entra_a_cero(self):
        rem, partida = self._prestamo_sin_rastro_de_la_salida()
        with self.assertRaisesMessage(ValidationError, self.diafragma.codigo):
            s.devolver_remision(rem, self.u, {partida.pk: 1})
        self.assertEqual(inventario.existencia(self.diafragma), 1)

    def test_facturar_venta_sin_cotizacion_genera_su_costo(self):
        rem = s.facturar_remision(self.remision(), self.u, "F-2201")
        self.assertEqual(rem.estado, EstadoRemision.FACTURADA)
        self.assertEqual(Apartado.objects.get(remision=rem).estado, EstadoApartado.CONSUMIDO)
        self.assertEqual(CostoVenta.objects.get().remision, rem)
        prueba = s.facturar_remision(self.remision("prueba", cantidad=1), self.u, "F-2202")
        self.assertEqual(prueba.estado, EstadoRemision.FACTURADA)
        self.assertEqual(CostoVenta.objects.count(), 1)

    def test_editar_y_vencer(self):
        rem = self.remision("prestamo", fecha_limite_devolucion=timezone.localdate() - timedelta(days=1))
        rem = s.guardar_remision(rem, self.u, datos={}, partidas=[{"producto": self.diafragma, "cantidad": 3,
                                                                   "precio_unitario": "1400"}])  # fmt: skip
        self.assertEqual(Apartado.objects.get(remision=rem, estado=EstadoApartado.ACTIVO).cantidad, 3)
        self.assertEqual(s.marcar_vencidas(), 1)
        rem.refresh_from_db()
        self.assertEqual(rem.estado, EstadoRemision.VENCIDA)


class RemisionDeCotizacion(Base):
    def setUp(self):
        self.u = self.usuario("direccion", "dir@prueba.mx")
        self.coe = fabrica.razon("COE")
        self.cliente = fabrica.cliente()
        self.p = fabrica.producto("00-1030-55", precio="1000", existencia=5)
        self.cot = comercial.guardar_cotizacion(None, self.u, razon_social=self.coe, datos={"cliente": self.cliente},
                                                partidas=[{"producto": self.p, "cantidad": 5}])  # fmt: skip
        comercial.convertir(comercial.cambiar_estado(self.cot, self.u, "enviada"), self.u, oc_cliente="OC-1", acciones=[])
        self.cot.refresh_from_db()
        almacen.apartar(self.p, 5, origen=Origen.COTIZACION, razon_social=self.coe, usuario=self.u,
                        cotizacion=self.cot, cliente=self.cliente)  # fmt: skip
        self.rem = self.guardar(None, 2)

    def guardar(self, remision, cantidad):
        return s.guardar_remision(remision, self.u, razon_social=self.coe,
                                  datos={"cliente": self.cliente, "tipo": "venta", "cotizacion": self.cot},
                                  partidas=[{"producto": self.p, "cantidad": cantidad, "precio_unitario": "1000"}])  # fmt: skip

    def apartado(self):
        """(lo que conserva la cotización, lo que tiene la remisión)."""
        en_cot = sum(a.pendiente for a in almacen.apartados_de_cotizacion(self.cot, self.p, self.coe))
        activos = self.rem.apartados.filter(estado=EstadoApartado.ACTIVO)
        return en_cot, sum(a.pendiente for a in activos)

    def test_el_alta_toma_solo_lo_suyo(self):
        self.assertEqual(self.apartado(), (3, 2))

    def test_editar_varias_veces_no_drena_la_cotizacion(self):
        for _ in range(3):
            self.guardar(self.rem, 2)
            self.assertEqual(self.apartado(), (3, 2))

    def test_subir_la_cantidad_toma_solo_la_diferencia(self):
        self.guardar(self.rem, 3)
        self.assertEqual(self.apartado(), (2, 3))

    def test_bajar_la_cantidad_no_le_quita_a_la_cotizacion(self):
        self.guardar(self.rem, 1)
        self.assertEqual(self.apartado(), (3, 1))
