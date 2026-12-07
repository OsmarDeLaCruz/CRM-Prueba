"""Solicitud desde OT -> orden de compra -> doble firma -> recepción con entrada a inventario y apartado."""

from decimal import Decimal as D

from django.core.exceptions import ValidationError
from djangom.inventario import servicios as inventario

from abasto import servicios as s
from abasto.models import Autorizador, EstadoSolicitud
from almacen.models import FichaProducto
from nucleo.tests import fabrica
from nucleo.tests.base import Base
from operacion import servicios as operacion
from operacion.models import EstadoMaterial


def autorizada(solicitud, usuario):
    return s.cambiar_estado_solicitud(solicitud, usuario, EstadoSolicitud.AUTORIZADA)


class Compra(Base):
    def setUp(self):
        self.compras = self.usuario("compras", "compras@prueba.mx")
        self.jefe = self.usuario("direccion", "jefe@prueba.mx")
        Autorizador.objects.create(usuario=self.jefe, monto_maximo=D("100000"))
        self.coe = fabrica.razon("COE")
        self.proveedor = fabrica.proveedor()
        self.motor = fabrica.producto("00-5010-20", costo="3000")
        fabrica.almacen()
        self.ot = operacion.crear_ot(self.compras, razon_social=self.coe,
                                     datos={"cliente": fabrica.cliente(), "descripcion": "Ensamble"})  # fmt: skip
        self.material = operacion.agregar_material(self.ot, self.compras, producto=self.motor, cantidad=2)
        self.solicitud = operacion.solicitar_compra_ot(self.ot, self.compras)

    def test_flujo_completo(self):
        orden = s.oc_desde_solicitudes(self.compras, razon_social=self.coe, proveedor=self.proveedor,
                                       solicitudes=[autorizada(self.solicitud, self.jefe)])  # fmt: skip
        self.solicitud.refresh_from_db()
        self.assertEqual(self.solicitud.estado, EstadoSolicitud.EN_COMPRA)
        self.assertEqual(self.solicitud.partidas.get().cantidad_ordenada, D("2"))
        with self.assertRaises(ValidationError):
            s.enviar_oc(orden, self.compras)
        ficha = s.autorizar_oc(orden, self.compras)
        self.assertFalse(ficha.autorizada)
        with self.assertRaises(ValidationError):
            s.autorizar_oc(orden, self.compras)
        self.assertTrue(s.autorizar_oc(orden, self.jefe).autorizada)
        s.enviar_oc(orden, self.compras)
        partida = orden.partidas.get()
        s.recibir_oc(orden, self.compras, {partida.pk: D("2")}, factura="A-778", medio="entrega_directa")
        self.assertEqual(inventario.existencia(self.motor), 2)
        self.assertEqual(inventario.disponible(self.motor), 0)
        self.material.refresh_from_db()
        self.assertEqual(self.material.estado, EstadoMaterial.APARTADO)
        self.solicitud.refresh_from_db()
        self.assertEqual(self.solicitud.estado, EstadoSolicitud.RECIBIDA)
        self.assertEqual(FichaProducto.objects.get(producto=self.motor).costo_ultimo, D("3000"))
        self.assertEqual(self.ot.semaforo()[0], "verde")


    def test_recepcion_entra_al_almacen_de_su_empresa(self):
        from almacen.servicios import almacen_de

        cdm = fabrica.razon("CDM")
        ot = operacion.crear_ot(self.compras, razon_social=cdm,
                                datos={"cliente": fabrica.cliente("Otro"), "descripcion": "Reparar"})  # fmt: skip
        operacion.agregar_material(ot, self.compras, producto=self.motor, cantidad=1)
        solicitud = operacion.solicitar_compra_ot(ot, self.compras)
        orden = s.oc_desde_solicitudes(self.compras, razon_social=cdm, proveedor=self.proveedor,
                                       solicitudes=[autorizada(solicitud, self.jefe)])  # fmt: skip
        s.autorizar_oc(orden, self.compras)
        s.autorizar_oc(orden, self.jefe)
        s.enviar_oc(orden, self.compras)
        s.recibir_oc(orden, self.compras, {orden.partidas.get().pk: D("1")})
        self.assertEqual(inventario.existencia(self.motor, almacen_de(cdm)), 1)
        self.assertEqual(inventario.existencia(self.motor, almacen_de(self.coe)), 0)

    def test_monto_maximo_del_autorizador(self):
        Autorizador.objects.filter(usuario=self.jefe).update(monto_maximo=D("1000"))
        orden = s.oc_desde_solicitudes(self.compras, razon_social=self.coe, proveedor=self.proveedor,
                                       solicitudes=[autorizada(self.solicitud, self.jefe)])  # fmt: skip
        with self.assertRaises(ValidationError):
            s.autorizar_oc(orden, self.jefe)

    def test_rechazo_con_motivo_y_transiciones(self):
        with self.assertRaises(ValidationError):
            s.cambiar_estado_solicitud(self.solicitud, self.compras, EstadoSolicitud.RECHAZADA)
        sol = s.cambiar_estado_solicitud(self.solicitud, self.compras, EstadoSolicitud.RECHAZADA, "Ya hay en otra")
        with self.assertRaises(ValidationError):
            s.cambiar_estado_solicitud(sol, self.compras, EstadoSolicitud.AUTORIZADA)


class FaltanteAtendidoAlRecibir(Compra):
    def faltante(self, *textos):
        from operacion import servicios_faltantes as sf

        partidas = [{"tipo": "otro", "descripcion": t, "cantidad": D("2")} for t in textos]
        faltante = sf.reportar_faltante(self.ot, self.compras, partidas)
        sf.comprar_faltante(faltante, self.compras)
        faltante.refresh_from_db()
        return faltante

    def orden(self, faltante):
        orden = s.oc_desde_solicitudes(self.compras, razon_social=self.coe, proveedor=self.proveedor,
                                       solicitudes=[autorizada(faltante.solicitud, self.jefe)])  # fmt: skip
        orden.partidas.update(costo_unitario=D("100"))
        s.autorizar_oc(orden, self.compras)
        s.autorizar_oc(orden, self.jefe)
        s.enviar_oc(orden, self.compras)
        return orden

    def test_completa_lo_atiende_y_avisa(self):
        from operacion.models import EstadoFaltante

        faltante = self.faltante("Sello")
        otro = self.faltante("Base")
        orden = self.orden(faltante)
        s.recibir_oc(orden, self.compras, {p.pk: D("2") for p in orden.partidas.all()})
        faltante.refresh_from_db()
        otro.refresh_from_db()
        self.assertEqual(faltante.estado, EstadoFaltante.ATENDIDO)
        self.assertEqual(faltante.resolucion, f"Material recibido en {orden.folio}")
        self.assertEqual(otro.estado, EstadoFaltante.PENDIENTE)

        from django.test import RequestFactory

        from nucleo.vistas_inicio import _faltantes

        peticion = RequestFactory().get("/")
        peticion.user = self.compras
        peticion.empresa = None
        textos = [t for t, _, _ in _faltantes(peticion)]
        self.assertTrue(any("Material recibido" in t for t in textos), textos)

    def test_parcial_no_lo_atiende(self):
        from operacion.models import EstadoFaltante

        faltante = self.faltante("Sello")
        orden = self.orden(faltante)
        s.recibir_oc(orden, self.compras, {p.pk: D("1") for p in orden.partidas.all()})
        faltante.refresh_from_db()
        self.assertEqual(faltante.estado, EstadoFaltante.PENDIENTE)
