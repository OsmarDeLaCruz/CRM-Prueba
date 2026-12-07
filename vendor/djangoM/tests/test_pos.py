"""djangom.pos: la venta de mostrador de punta a punta sobre ventas, inventario y pagos. Nuevo, sin proyecto de origen."""

import uuid

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import override_settings

from djangom.auditoria.bitacora import registros_de
from djangom.inventario import servicios as inventario
from djangom.inventario.models import Almacen, Existencia, Reserva
from djangom.inventario.servicios import SinExistencia
from djangom.pagos import servicios as pagos
from djangom.pagos.models import Pago, Tipo
from djangom.pos import consultas
from djangom.pos import servicios as pos
from djangom.pos.corte import Recibido
from djangom.pos.models import EstadoMostrador, MovimientoCaja, Turno, VentaMostrador
from djangom.ventas.models import Estado, Venta
from tests.pos_base import AJUSTES_POS, Base, D


class VentaCompletaTests(Base):
    def test_venta_con_inventario_y_saldo(self):
        turno = self.abrir()
        hecha = self.vender(turno, cobros=[Recibido("01", D("300"))])
        venta = hecha.venta
        venta.refresh_from_db()
        self.assertEqual(venta.estado, Estado.ENTREGADA)
        self.assertEqual(venta.cliente, self.publico)
        self.assertEqual(venta.total, D("232"))
        self.assertTrue(venta.folio_pedido)
        self.assertEqual(self.existencia(), D("8"))
        self.assertEqual(inventario.existencia(self.tornillo, self.central), D("0"))
        self.assertEqual(pagos.saldo_de(venta), D("0"))
        self.assertEqual(hecha.cambio, D("68"))
        self.assertEqual([(p.forma_pago, p.monto, p.tipo) for p in Pago.objects.filter(venta=venta)],
                         [("01", D("232"), Tipo.LIQUIDACION)])  # fmt: skip

    def test_no_toca_el_almacen_por_defecto(self):
        """El por defecto no tiene piezas: una venta que aparte ahí fallaría; aquí no aparta nada."""
        turno = self.abrir()
        self.vender(turno)
        self.assertFalse(Reserva.objects.filter(activa=True).exists())
        self.assertFalse(Existencia.objects.filter(almacen=self.central, reservado__gt=0).exists())

    def test_sin_almacen_por_defecto_decidible_tambien_vende(self):
        Almacen.objects.filter(pk=self.central.pk).update(por_defecto=False)
        turno = self.abrir()
        self.vender(turno)
        self.assertEqual(self.existencia(), D("8"))

    def test_sin_existencia_no_deja_nada(self):
        turno = self.abrir()
        ventas_antes = Venta.objects.count()
        with self.assertRaises(SinExistencia):
            self.vender(turno, [pos.Linea(self.tornillo, D("11"))], [Recibido("01", D("2000"))])
        self.assertEqual(Venta.objects.count(), ventas_antes)
        self.assertFalse(Pago.objects.exists())
        self.assertFalse(VentaMostrador.objects.exists())
        self.assertEqual(self.existencia(), D("10"))

    def test_servicio_sin_inventario(self):
        hecha = self.vender(self.abrir(), [pos.Linea(self.servicio, D("1"))], [Recibido("01", D("30"))])
        self.assertEqual(hecha.venta.total, D("30"))

    def test_varias_formas_de_pago_y_cambio_en_efectivo(self):
        turno = self.abrir()
        hecha = self.vender(
            turno, [pos.Linea(self.tornillo, D("3"))],  # 348
            [Recibido("04", D("100"), "voucher-1"), Recibido("03", D("48"), "spei-2"), Recibido("01", D("500"))],
        )  # fmt: skip
        filas = {p.forma_pago: p for p in Pago.objects.filter(venta=hecha.venta)}
        self.assertEqual({f: p.monto for f, p in filas.items()}, {"01": D("200"), "04": D("100"), "03": D("48")})
        self.assertEqual(filas["04"].referencia, "voucher-1")
        self.assertEqual(hecha.cambio, D("300"))
        self.assertEqual(hecha.venta.forma_pago, "01")
        self.assertEqual(pagos.saldo_de(hecha.venta), D("0"))
        self.assertEqual(hecha.recibos.count(), 3)

    def test_no_alcanza_no_vende(self):
        with self.assertRaisesMessage(ValidationError, "Faltan"):
            self.vender(self.abrir(), cobros=[Recibido("01", D("100"))])
        self.assertFalse(Venta.objects.exists())
        self.assertEqual(self.existencia(), D("10"))

    def test_forma_no_aceptada_y_montos_malos(self):
        turno = self.abrir()
        with self.assertRaisesMessage(ValidationError, "no acepta"):
            self.vender(turno, cobros=[Recibido("99", D("232"))])
        with self.assertRaises(ValidationError):
            self.vender(turno, cobros=[Recibido("01", D("-1"))])
        with self.assertRaises(ValidationError):
            self.vender(turno, cobros=[Recibido("01", "abc")])

    def test_precio_de_la_lista_de_la_caja(self):
        pos.guardar_caja(self.supervisor, {"lista": self.mayoreo}, self.caja)
        self.caja.refresh_from_db()
        hecha = self.vender(self.abrir(), cobros=[Recibido("01", D("185.60"))])
        self.assertEqual(hecha.venta.total, D("185.60"))
        self.assertEqual(hecha.venta.lista, self.mayoreo)
        self.assertEqual(hecha.venta.partidas.get().precio_unitario, D("80"))

    @override_settings(DJANGOM={**AJUSTES_POS})
    def test_cliente_de_mostrador_configurable(self):
        pos.guardar_caja(self.supervisor, {"cliente": None}, self.caja)
        self.caja.refresh_from_db()
        turno = self.abrir()
        with self.assertRaisesMessage(ValidationError, "no tiene cliente de mostrador"):
            self.vender(turno)
        with override_settings(DJANGOM={**AJUSTES_POS, "POS_CLIENTE_MOSTRADOR": self.cliente.pk}):
            self.assertEqual(self.vender(turno).venta.cliente, self.cliente)
        self.assertEqual(self.vender(turno, cliente=self.otro_cliente()).venta.cliente.nombre, "Otro mostrador")

    def otro_cliente(self):
        from djangom.contactos import servicios as contactos

        return contactos.crear(self.gerente, {"tipo": "persona", "nombre": "Otro mostrador"})

    def test_busqueda_por_codigo(self):
        self.assertEqual(consultas.producto_por_codigo(" t-1 "), self.tornillo)
        self.assertIsNone(consultas.producto_por_codigo("nada"))
        self.assertIn(self.tornillo, list(consultas.coincidencias("Tornil")))
        ficha = consultas.ficha(self.tornillo, self.caja)
        self.assertEqual((ficha["precio"], D(ficha["disponible"])), ("100.0000", D("10")))


class DobleEnvioTests(Base):
    def test_la_misma_clave_no_cobra_dos_veces(self):
        turno = self.abrir()
        clave = uuid.uuid4()
        primera = self.vender(turno, clave=clave)
        segunda = self.vender(turno, clave=clave)
        self.assertEqual(primera.pk, segunda.pk)
        self.assertFalse(primera.repetida)
        self.assertTrue(segunda.repetida)
        self.assertEqual(Pago.objects.count(), 1)
        self.assertEqual(self.existencia(), D("8"))

    def test_reintento_con_el_turno_ya_cerrado_devuelve_la_venta(self):
        turno = self.abrir()
        clave = uuid.uuid4()
        primera = self.vender(turno, clave=clave)
        pos.cerrar_turno(turno, self.cajero, {"01": "732"})
        self.assertEqual(self.vender(turno, clave=clave).pk, primera.pk)

    def test_la_misma_clave_con_otro_contenido_es_error(self):
        turno = self.abrir()
        clave = uuid.uuid4()
        self.vender(turno, clave=clave)
        with self.assertRaisesMessage(ValidationError, "ya se usó"):
            self.vender(turno, [pos.Linea(self.tornillo, D("1"))], [Recibido("01", D("116"))], clave=clave)
        self.assertEqual(Pago.objects.count(), 1)

    def test_falta_la_clave(self):
        with self.assertRaises(ValidationError):
            pos.vender(self.abrir(), self.cajero, [pos.Linea(self.tornillo)], [Recibido("01", D("116"))], clave=None)


class TurnoTests(Base):
    def test_una_sola_caja_abierta_por_turno(self):
        self.abrir()
        with self.assertRaisesMessage(ValidationError, "ya tiene abierto"):
            self.abrir()

    def test_la_base_tambien_lo_impide(self):
        turno = self.abrir()
        with self.assertRaises(IntegrityError), transaction.atomic():
            Turno.objects.create(folio="X-1", caja=self.caja, fondo=D("0"), abrio=self.cajero)
        self.assertEqual(Turno.objects.filter(caja=self.caja, estado="abierto").get(), turno)

    def test_reabre_despues_de_cerrar(self):
        pos.cerrar_turno(self.abrir("0"), self.cajero, {"01": "0"})
        self.assertTrue(self.abrir("10").abierto)

    def test_caja_inactiva_no_abre_y_fondo_negativo(self):
        with self.assertRaises(ValidationError):
            self.abrir("-1")
        pos.guardar_caja(self.supervisor, {"activa": False}, self.caja)
        with self.assertRaisesMessage(ValidationError, "inactiva"):
            self.abrir()

    def test_con_turno_abierto_no_cambia_el_almacen(self):
        self.abrir()
        with self.assertRaisesMessage(ValidationError, "ciérralo"):
            pos.guardar_caja(self.supervisor, {"almacen": self.central}, self.caja)

    def test_corte_dorado(self):
        """Fondo 500. Venta 232 en efectivo (entregan 300), venta 348 con 100 de tarjeta y 248 de efectivo, entrada 50,
        retiro 200. Efectivo esperado: 500 + 232 + 248 + 50 − 200 = 830. Tarjeta: 100."""
        turno = self.abrir()
        self.vender(turno, cobros=[Recibido("01", D("300"))])
        self.vender(turno, [pos.Linea(self.tornillo, D("3"))], [Recibido("04", D("100")), Recibido("01", D("248"))])
        pos.registrar_movimiento(turno, self.cajero, "entrada", "50", "Morralla")
        pos.registrar_movimiento(turno, self.cajero, "retiro", "200", "A la bóveda")
        cerrado = pos.cerrar_turno(turno, self.cajero, {"01": "825.50", "04": "100"})
        corte = consultas.corte_de(cerrado)
        self.assertEqual(corte.linea("01").esperado, D("830"))
        self.assertEqual(corte.linea("01").diferencia, D("-4.50"))
        self.assertEqual(corte.linea("04").esperado, D("100"))
        self.assertEqual((corte.esperado, corte.contado, corte.diferencia), (D("930"), D("925.50"), D("-4.50")))
        arqueo = {a.forma_pago: (a.esperado, a.contado, a.diferencia) for a in cerrado.arqueo.all()}
        self.assertEqual(arqueo, {"01": (D("830"), D("825.50"), D("-4.50")), "04": (D("100"), D("100"), D("0"))})

    def test_el_corte_sale_solo_de_cobros_y_movimientos(self):
        """Un cobro de cobranza a otra venta no es del turno: no entra aunque sea de hoy y del mismo cliente."""
        turno = self.abrir()
        self.vender(turno)
        pagos.registrar_cobro(self.publico, "40", documentos=[], anticipo=True, forma_pago="01")
        self.assertEqual(consultas.corte_de(turno).linea("01").esperado, D("732"))

    def test_cierre_exige_lo_contado(self):
        turno = self.abrir()
        self.vender(turno, cobros=[Recibido("04", D("232"))])
        with self.assertRaises(ValidationError) as caso:
            pos.cerrar_turno(turno, self.cajero, {})
        self.assertEqual(set(caso.exception.message_dict), {"contado_01", "contado_04"})
        turno.refresh_from_db()
        self.assertTrue(turno.abierto)
        with self.assertRaises(ValidationError):
            pos.cerrar_turno(turno, self.cajero, {"01": "-1", "04": "232"})

    def test_retiro_no_saca_mas_de_lo_que_hay(self):
        turno = self.abrir("100")
        with self.assertRaisesMessage(ValidationError, "no se pueden sacar"):
            pos.registrar_movimiento(turno, self.cajero, "retiro", "100.01", "De más")
        pos.registrar_movimiento(turno, self.cajero, "retiro", "100", "Todo")

    def test_movimiento_idempotente_y_reverso(self):
        turno = self.abrir("100")
        clave = uuid.uuid4()
        uno = pos.registrar_movimiento(turno, self.cajero, "entrada", "50", "Morralla", clave=clave)
        dos = pos.registrar_movimiento(turno, self.cajero, "entrada", "50", "Morralla", clave=clave)
        self.assertEqual(uno.pk, dos.pk)
        self.assertTrue(dos.repetido)
        with self.assertRaisesMessage(ValidationError, "ya se usó"):
            pos.registrar_movimiento(turno, self.cajero, "entrada", "70", "Otra", clave=clave)
        reverso = pos.revertir_movimiento(uno, self.cajero, "Mal capturado")
        self.assertEqual(reverso.tipo, "retiro")
        self.assertEqual(consultas.corte_de(turno).linea("01").esperado, D("100"))
        with self.assertRaisesMessage(ValidationError, "ya estaba revertido"):
            pos.revertir_movimiento(uno, self.cajero, "Otra vez")
        with self.assertRaisesMessage(ValidationError, "no se revierte"):
            pos.revertir_movimiento(reverso, self.cajero, "Otra vez")

    def test_movimiento_solo_se_inserta(self):
        movimiento = pos.registrar_movimiento(self.abrir(), self.cajero, "entrada", "50", "Morralla")
        with self.assertRaises(TypeError):
            movimiento.save()
        with self.assertRaises(TypeError):
            movimiento.delete()
        with self.assertRaises(TypeError):
            MovimientoCaja.objects.all().update(monto=D("1"))
        with self.assertRaises(TypeError):
            MovimientoCaja.objects.all().delete()


class ReversosTests(Base):
    def test_cancelar_en_turno_abierto(self):
        turno = self.abrir()
        hecha = self.vender(
            turno, [pos.Linea(self.tornillo, D("3"))], [Recibido("04", D("100")), Recibido("01", D("300"))]
        )
        cancelada = pos.cancelar_venta(hecha, self.supervisor, "Se capturó mal")
        self.assertEqual(cancelada.estado, EstadoMostrador.CANCELADA)
        self.assertEqual(self.existencia(), D("10"))
        cancelada.venta.refresh_from_db()
        self.assertEqual(cancelada.venta.estado, Estado.CANCELADA)
        self.assertEqual(pagos.saldo_de(cancelada.venta), D("0"))
        corte = consultas.corte_de(turno)
        self.assertEqual(corte.linea("01").esperado, D("500"))
        self.assertEqual(corte.linea("04").esperado, D("0"))
        self.assertEqual(corte.linea("04").devoluciones, D("100"))
        self.assertEqual(consultas.totales_de(consultas.ventas_de(self.supervisor, turno=turno)), {})
        self.assertFalse(Reserva.objects.filter(activa=True).exists())
        with self.assertRaisesMessage(ValidationError, "ya estaba cancelada"):
            pos.cancelar_venta(hecha, self.supervisor, "Otra vez")

    def test_devolucion_en_el_mismo_turno(self):
        turno = self.abrir()
        hecha = self.vender(turno, cobros=[Recibido("04", D("32")), Recibido("01", D("200"))])
        devuelta = pos.devolver_venta(hecha, self.supervisor, "No le quedó")
        self.assertEqual(devuelta.estado, EstadoMostrador.DEVUELTA)
        self.assertEqual(self.existencia(), D("10"))
        self.assertEqual(pagos.saldo_de(devuelta.venta), D("0"))
        filas = Pago.objects.filter(venta=devuelta.venta, tipo=Tipo.DEVOLUCION)
        self.assertEqual({p.forma_pago: p.monto for p in filas}, {"01": D("-200"), "04": D("-32")})
        corte = consultas.corte_de(turno)
        self.assertEqual((corte.linea("01").esperado, corte.linea("04").esperado), (D("500"), D("0")))

    def test_devolucion_toda_en_una_forma(self):
        turno = self.abrir()
        hecha = self.vender(turno, cobros=[Recibido("04", D("232"))])
        pos.devolver_venta(hecha, self.supervisor, "No sirvió", forma_pago="01")
        corte = consultas.corte_de(turno)
        self.assertEqual((corte.linea("01").esperado, corte.linea("04").esperado), (D("268"), D("232")))

    def test_devolucion_de_un_turno_cerrado_no_lo_cambia(self):
        primero = self.abrir()
        hecha = self.vender(primero)
        pos.cerrar_turno(primero, self.cajero, {"01": "732"})
        antes = consultas.corte_de(primero)
        with self.assertRaisesMessage(ValidationError, "no tiene turno abierto"):
            pos.devolver_venta(hecha, self.supervisor, "Regresó")
        segundo = self.abrir("100")
        with self.assertRaisesMessage(ValidationError, "no se pueden sacar"):
            pos.devolver_venta(hecha, self.supervisor, "Regresó")
        pos.registrar_movimiento(segundo, self.cajero, "entrada", "200", "De la bóveda")
        devuelta = pos.devolver_venta(hecha, self.supervisor, "Regresó")
        self.assertEqual(devuelta.deshecha_en, segundo)
        primero.refresh_from_db()
        self.assertEqual(consultas.corte_de(primero), antes)
        self.assertEqual(consultas.totales_de(consultas.ventas_de(self.supervisor, turno=primero))["MXN"]["total"], D("232"))
        corte = consultas.corte_de(segundo)
        self.assertEqual((corte.linea("01").devoluciones, corte.linea("01").esperado), (D("232"), D("68")))
        self.assertEqual(self.existencia(), D("10"))

    def test_turno_cerrado_no_cambia(self):
        turno = self.abrir()
        hecha = self.vender(turno)
        movimiento = pos.registrar_movimiento(turno, self.cajero, "entrada", "1", "Morralla")
        pos.cerrar_turno(turno, self.cajero, {"01": "733"})
        pagos_antes, existencia_antes = Pago.objects.count(), self.existencia()
        for intento in (
            lambda: self.vender(turno),
            lambda: pos.cancelar_venta(hecha, self.supervisor, "Tarde"),
            lambda: pos.registrar_movimiento(turno, self.cajero, "entrada", "1", "Tarde"),
            lambda: pos.revertir_movimiento(movimiento, self.cajero, "Tarde"),
            lambda: pos.cerrar_turno(turno, self.cajero, {"01": "1"}),
            lambda: pos.devolver_venta(hecha, self.supervisor, "Tarde", turno=turno),
        ):
            with self.assertRaisesMessage(pos.TurnoCerrado, "ya está cerrado"):
                intento()
        self.assertEqual((Pago.objects.count(), self.existencia()), (pagos_antes, existencia_antes))
        self.assertEqual(turno.arqueo.get().contado, D("733"))
        hecha.refresh_from_db()
        self.assertEqual(hecha.estado, EstadoMostrador.VIGENTE)

    def test_devolucion_en_turno_de_otra_caja(self):
        hecha = self.vender(self.abrir())
        otra = pos.guardar_caja(self.supervisor, {"nombre": "Caja 2", "almacen": self.tienda, "cliente": self.publico})
        with self.assertRaisesMessage(ValidationError, "misma caja"):
            pos.devolver_venta(hecha, self.supervisor, "Regresó", turno=self.abrir(caja=otra))

    def test_motivo_obligatorio(self):
        hecha = self.vender(self.abrir())
        with self.assertRaises(ValidationError):
            pos.cancelar_venta(hecha, self.supervisor, " ")
        with self.assertRaises(ValidationError):
            pos.devolver_venta(hecha, self.supervisor, "")

    def test_con_factura_no_se_deshace(self):
        hecha = self.vender(self.abrir())
        self.assertEqual(pos.marcar_facturadas([hecha], self.supervisor, "GLOBAL-1"), 1)
        hecha.refresh_from_db()
        with self.assertRaisesMessage(ValidationError, "GLOBAL-1"):
            pos.cancelar_venta(hecha, self.supervisor, "Tarde")


class ConsultaTests(Base):
    def test_no_facturadas_del_periodo(self):
        from djangom.periodo import periodo_mes

        turno = self.abrir()
        facturada = self.vender(turno)
        pendiente = self.vender(turno)
        cancelada = self.vender(turno)
        pos.cancelar_venta(cancelada, self.supervisor, "Mal")
        pos.marcar_facturadas([facturada], self.supervisor, "GLOBAL-1")
        hoy = facturada.venta.fecha
        periodo = periodo_mes(hoy.year, hoy.month)
        qs = consultas.ventas_de(self.mirador, periodo=periodo, no_facturadas=True)
        self.assertEqual([m.pk for m in qs], [pendiente.pk])
        self.assertEqual(consultas.totales_de(qs)["MXN"]["total"], D("232"))
        self.assertEqual(consultas.totales_de(qs)["MXN"]["traslados"], D("32"))
        otro_mes = periodo_mes(hoy.year - 1, hoy.month)
        self.assertFalse(consultas.ventas_de(self.mirador, periodo=otro_mes).exists())

    def test_marcar_dos_veces_es_error_todo_o_nada(self):
        turno = self.abrir()
        uno, dos = self.vender(turno), self.vender(turno)
        pos.marcar_facturadas([uno], self.supervisor, "A")
        with self.assertRaisesMessage(ValidationError, "ya está en la factura"):
            pos.marcar_facturadas([dos, uno], self.supervisor, "B")
        dos.refresh_from_db()
        self.assertEqual(dos.factura, "")

    def test_ticket(self):
        from djangom.pos import tickets

        hecha = self.vender(self.abrir(), cobros=[Recibido("01", D("300"))])
        html = tickets.html_de(hecha)
        self.assertIn("Comercio Ejemplo", html)
        self.assertIn("Cambio", html)
        self.assertIn("68.00", html)
        self.assertIn(str(hecha.venta), html)
        pos.cancelar_venta(hecha, self.supervisor, "Mal")
        hecha.refresh_from_db()
        self.assertIn("CANCELADA", tickets.html_de(hecha))

    def test_queda_en_la_bitacora(self):
        turno = self.abrir()
        self.vender(turno)
        pos.cerrar_turno(turno, self.cajero, {"01": "732"})
        self.assertGreaterEqual(registros_de(turno).count(), 3)
