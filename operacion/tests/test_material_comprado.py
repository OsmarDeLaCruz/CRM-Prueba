"""Lo que se compra para una OT y no entra al almacén (componente libre, producto no inventariable): al llegar completo
deja de faltar y la OT termina."""

from decimal import Decimal as D

from django.core.exceptions import ValidationError
from django.urls import reverse

from abasto import servicios as abasto
from abasto.models import Autorizador, EstadoSolicitud
from comercial import servicios as comercial
from nucleo.tests import fabrica
from nucleo.tests.base import Base
from operacion import servicios as s
from operacion.models import EstadoMaterial as M
from operacion.models import EstadoOT as EO


class DatosAcoplamiento(Base):
    def setUp(self):
        self.coe = fabrica.razon("COE")
        self.dir = self.usuario("direccion", "dir@prueba.mx")
        self.compras = self.usuario("compras", "compras@prueba.mx")
        Autorizador.objects.create(usuario=self.dir)
        self.bomba = fabrica.producto("BOMBA", precio="5000", costo="1000")

    def aceptada(self, *, costo="500", moneda="MXN", cantidad="2", producto=None):
        cot = comercial.guardar_cotizacion(
            None, self.dir, razon_social=self.coe, datos={"cliente": fabrica.cliente(), "vendedor": self.dir},
            partidas=[{"producto": self.bomba, "cantidad": 1}],
        )  # fmt: skip
        partida = cot.venta.partidas.get()
        comercial.guardar_componentes(cot, self.dir, partida, [
            {"producto": producto, "descripcion": "Cople libre", "cantidad": D(cantidad), "costo_unitario": D(costo),
             "moneda": moneda, "requiere_compra": True},
        ])  # fmt: skip
        cot = comercial.cambiar_estado(cot, self.dir, "enviada")
        resultado = comercial.convertir(cot, self.dir, oc_cliente="OC-1", acciones=[{"partida": partida, "accion": "ot"}])
        return resultado["ordenes_trabajo"][0], resultado["solicitudes_compra"][0]

    def orden(self, solicitud):
        solicitud = abasto.cambiar_estado_solicitud(solicitud, self.dir, EstadoSolicitud.AUTORIZADA)
        return abasto.oc_desde_solicitudes(self.compras, razon_social=self.coe, proveedor=fabrica.proveedor(),
                                           solicitudes=[solicitud])  # fmt: skip

    def enviada(self, solicitud):
        orden = self.orden(solicitud)
        orden.partidas.filter(costo_unitario=0).update(costo_unitario=D("500"))
        abasto.autorizar_oc(orden, self.dir)
        return abasto.enviar_oc(orden, self.compras)

    def recibir(self, orden, cantidad):
        partida = orden.partidas.get()
        abasto.recibir_oc(orden, self.compras, {partida.pk: D(cantidad)})

    def estado_de(self, ot):
        return ot.materiales.get().estado


class Recepcion(DatosAcoplamiento):
    def test_de_aceptar_a_terminar_la_ot(self):
        ot, solicitud = self.aceptada()
        self.assertEqual(self.estado_de(ot), M.REQUIERE_COMPRA)
        self.recibir(self.enviada(solicitud), "2")
        self.assertEqual(self.estado_de(ot), M.SURTIDO)
        self.assertEqual(ot.semaforo()[0], "verde")
        self.client.force_login(self.dir)
        equipo = ot.equipos.get()
        self.client.post(reverse("operacion:ot_terminar", args=[ot.pk]), {f"series_{equipo.pk}": "SN-1"})
        ot.refresh_from_db()
        self.assertEqual(ot.estado, EO.TERMINADA)
        solicitud.refresh_from_db()
        self.assertEqual(solicitud.estado, EstadoSolicitud.RECIBIDA)

    def test_libre_al_que_compras_le_puso_producto_se_aparta_y_no_se_da_por_surtido(self):
        ot, solicitud = self.aceptada()
        orden = self.enviada(solicitud)
        pieza = fabrica.producto("COPLE", precio="900", costo="500", existencia=0)
        orden.partidas.update(producto=pieza, inventariable=True)
        self.recibir(orden, "2")
        material = ot.materiales.get()
        self.assertEqual((material.estado, material.producto), (M.APARTADO, pieza))
        s.surtir_material(material, self.dir)
        material.refresh_from_db()
        self.assertEqual(material.estado, M.SURTIDO)

    def test_parcial_sigue_faltando_hasta_completar_en_otra_recepcion(self):
        ot, solicitud = self.aceptada()
        orden = self.enviada(solicitud)
        self.recibir(orden, "1")
        self.assertEqual(self.estado_de(ot), M.REQUIERE_COMPRA)
        equipo = ot.equipos.get()
        with self.assertRaisesMessage(ValidationError, "Falta material"):
            s.terminar_ot(ot, self.dir, {equipo.pk: ["SN-1"]})
        self.recibir(orden, "1")
        self.assertEqual(self.estado_de(ot), M.SURTIDO)
        s.terminar_ot(ot, self.dir, {equipo.pk: ["SN-1"]})

    def test_producto_no_inventariable_tampoco_se_atora(self):
        servicio = fabrica.producto("SERV", costo="500", inventariable=False)
        ot, solicitud = self.aceptada(producto=servicio)
        self.recibir(self.enviada(solicitud), "2")
        self.assertEqual(self.estado_de(ot), M.SURTIDO)

    def test_pieza_inventariable_parcial_se_aparta_al_completar(self):
        pieza = fabrica.producto("PIEZA", costo="500")
        ot, solicitud = self.aceptada(producto=pieza)
        orden = self.enviada(solicitud)
        self.recibir(orden, "1")
        self.assertEqual(self.estado_de(ot), M.REQUIERE_COMPRA)
        self.recibir(orden, "1")
        self.assertEqual(self.estado_de(ot), M.APARTADO)

    def test_material_quitado_antes_de_recibir_no_revive(self):
        ot, solicitud = self.aceptada()
        orden = self.enviada(solicitud)
        ot.materiales.update(estado=M.CANCELADO)
        self.recibir(orden, "2")
        self.assertEqual(self.estado_de(ot), M.CANCELADO)

    def test_quitar_en_compra_lo_dice_y_ya_recibido_dice_que_llego(self):
        ot, solicitud = self.aceptada()
        orden = self.enviada(solicitud)
        material = ot.materiales.get()
        with self.assertRaisesMessage(ValidationError, "ya está en compra"):
            s.cancelar_material(material, self.dir, "Sobra")
        self.recibir(orden, "1")
        with self.assertRaises(ValidationError) as parcial:
            s.cancelar_material(material, self.dir, "Sobra")
        self.assertIn("ya llegó", parcial.exception.messages[0])
        self.assertNotIn("en compra", parcial.exception.messages[0])
        self.recibir(orden, "1")
        with self.assertRaises(ValidationError) as completo:
            s.cancelar_material(material, self.dir, "Sobra")
        self.assertNotIn("en compra", completo.exception.messages[0])
        self.assertNotIn("almacén", completo.exception.messages[0])
        self.assertEqual(self.estado_de(ot), M.SURTIDO)
