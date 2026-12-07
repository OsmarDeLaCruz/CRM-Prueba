"""djangom.pos: devolver una parte de una venta. Antes era devolver todo y volver a vender (decisión del usuario, 2026-11-05).

Lo que cuidan: el corte recibe el dinero por la vía de reversos, lo ya revertido desde `pagos` no sale otra vez, regresa solo
lo devuelto y solo si se inventaría, y el turno cerrado no cambia.
"""

import uuid
from pathlib import Path
from unittest import mock, skipUnless

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, TransactionTestCase, override_settings
from django.urls import reverse

from djangom import acciones
from djangom.acciones.models import Ejecucion, Evento, Resultado
from djangom.auditoria import registros_de
from djangom.catalogo.models import Producto
from djangom.contactos.models import Contacto
from djangom.inventario import servicios as inventario
from djangom.inventario.models import Almacen, Movimiento
from djangom.pagos import saldos
from djangom.pagos import servicios as pagos
from djangom.pagos.models import Pago, Tipo
from djangom.pos import consultas, corte, vistas
from djangom.pos import servicios as pos
from djangom.pos.corte import Recibido
from djangom.pos.models import Caja, EstadoMostrador, ReciboTurno, Turno
from djangom.ventas import notas
from djangom.ventas.models import NotaCredito, Venta
from djangom.ventas.servicios import TransicionInvalida
from tests import test_inventario_hilos
from tests.pos_base import AJUSTES_POS, Base, D
from tests.test_folios import _admite_hilos


class ReembolsoDorado(SimpleTestCase):
    def test_lo_pagado_de_mas_sin_pasar_de_la_nota(self):
        casos = [
            ("116", "-116", "116"),  # pagada completa
            ("116", "0", "0"),  # `pagos` ya revirtió lo que se devuelve
            ("116", "116", "0"),  # debe todavía
            ("116", "-50", "50"),  # revirtió una parte
            ("116", "-300", "116"),  # hay pagado de más por otra cosa: no sale de esta nota
            ("0", "-10", "0"),
        ]
        for total, saldo, sale in casos:
            with self.subTest(total=total, saldo=saldo):
                self.assertEqual(corte.monto_a_reembolsar(D(total), D(saldo)), D(sale))

    def test_reparto_por_forma(self):
        cobrado = {"01": D("100"), "04": D("300"), "28": D("0"), "03": D("-5")}
        self.assertEqual(corte.repartir_reembolso(D("50"), cobrado), (("04", D("50")),))
        self.assertEqual(corte.repartir_reembolso(D("350"), cobrado), (("04", D("300")), ("01", D("50"))))
        self.assertEqual(corte.repartir_reembolso(D("50"), cobrado, "03"), (("03", D("50")),))
        self.assertEqual(corte.repartir_reembolso(D("0"), cobrado), ())
        self.assertEqual(corte.repartir_reembolso(D("10"), {"01": D("10"), "04": D("10")}), (("01", D("10")),))
        with self.assertRaises(ValidationError) as caso:
            corte.repartir_reembolso(D("401"), cobrado)
        self.assertIn("forma_pago", caso.exception.message_dict)


class DevolverParteBase(Base):
    def setUp(self):
        self.turno = self.abrir()

    def devolver(self, hecha, cantidades=None, *, usuario=None, **extra):
        if cantidades is None:
            cantidades = {hecha.venta.partidas.first().pk: D("1")}
        extra.setdefault("clave", uuid.uuid4())
        return pos.devolver_parcial(hecha, usuario or self.supervisor, cantidades, "No le quedó", **extra)

    def saldo(self, hecha):
        return saldos.saldo_de(Venta.objects.get(pk=hecha.venta_id))

    def efectivo(self, turno=None):
        return consultas.corte_de(turno or self.turno).linea("01")


class DevolverParteTests(DevolverParteBase):
    def test_nota_inventario_y_dinero_de_una_pieza_de_dos(self):
        hecha = self.vender(self.turno)
        self.assertEqual((self.existencia(), self.efectivo().esperado), (D("8"), D("732")))
        nota = self.devolver(hecha)
        self.assertEqual((nota.total, nota.origen), (D("116.00"), "pos"))
        self.assertEqual(self.existencia(), D("9"))
        linea = self.efectivo()
        self.assertEqual((linea.cobros, linea.devoluciones, linea.esperado), (D("232"), D("116"), D("616")))
        fila = consultas.reembolsos_de(nota).get()
        self.assertEqual((fila.monto, fila.forma_pago, fila.tipo), (D("-116.00"), "01", Tipo.DEVOLUCION))
        self.assertTrue(ReciboTurno.objects.filter(turno=self.turno, mostrador=hecha, grupo=fila.grupo).exists())
        hecha.refresh_from_db()
        self.assertEqual(hecha.estado, EstadoMostrador.VIGENTE)
        self.assertEqual(self.saldo(hecha), D("0"))
        self.assertEqual(hecha.venta.estado, "entregada")
        self.assertEqual(hecha.venta.total, D("232.00"))

    def test_la_nota_que_emitir_resuelve_como_repetida_no_mueve_nada(self):
        """Hallazgo del consejo del 2026-11-06. El gemelo termina entre el último chequeo y el candado de la venta: `emitir`
        devuelve su nota, y este envío no repite ni el dinero ni la bitácora del turno."""
        hecha = self.vender(self.turno)
        clave = uuid.uuid4()
        p = hecha.venta.partidas.get()
        nota = self.devolver(hecha, {p.pk: D("1")}, clave=clave)
        real, llamadas = notas.hecha, []

        def ciega(*args):
            llamadas.append(args)
            return None if len(llamadas) <= 2 else real(*args)

        recibos, eventos = ReciboTurno.objects.count(), registros_de(Turno).count()
        with mock.patch.object(notas, "hecha", ciega):
            otra = self.devolver(hecha, {p.pk: D("1")}, clave=clave)
        self.assertTrue(otra.repetida)
        self.assertEqual(otra.pk, nota.pk)
        self.assertEqual(ReciboTurno.objects.count(), recibos)
        self.assertEqual(registros_de(Turno).count(), eventos)
        self.assertEqual(self.efectivo().devoluciones, D("116"))

    def test_en_varias_veces_llega_al_total_y_queda_devuelta(self):
        hecha = self.vender(self.turno, [pos.Linea(self.tornillo, D("3"))], [Recibido("01", D("348"))])
        p = hecha.venta.partidas.get()
        for _ in range(3):
            self.devolver(hecha, {p.pk: D("1")})
            hecha.refresh_from_db()
        self.assertEqual(hecha.estado, EstadoMostrador.DEVUELTA)
        self.assertEqual(hecha.deshecha_en, self.turno)
        self.assertEqual(self.existencia(), D("10"))
        self.assertEqual(self.efectivo().esperado, D("500"))
        self.assertEqual(self.saldo(hecha), D("0"))
        with self.assertRaisesMessage(ValidationError, "ya estaba devuelta"):
            self.devolver(hecha, {p.pk: D("1")})

    def test_no_se_devuelve_de_mas(self):
        hecha = self.vender(self.turno)
        p = hecha.venta.partidas.get()
        self.devolver(hecha, {p.pk: D("1.5")})
        with self.assertRaises(ValidationError) as caso:
            self.devolver(hecha, {p.pk: D("1")})
        self.assertIn(f"cantidad_{p.pk}", caso.exception.message_dict)
        self.assertEqual(NotaCredito.objects.count(), 1)
        self.assertEqual(self.existencia(), D("8") + D("1.5"))

    def test_solo_regresa_lo_que_se_inventaria(self):
        hecha = self.vender(
            self.turno, [pos.Linea(self.tornillo, D("1")), pos.Linea(self.servicio, D("2"))], [Recibido("01", D("176"))]
        )
        tornillo, servicio = hecha.venta.partidas.order_by("orden")
        antes = Movimiento.objects.count()
        nota = self.devolver(hecha, {servicio.pk: D("1")})
        self.assertEqual(Movimiento.objects.count(), antes)
        self.assertEqual((nota.total, nota.partidas.get().movimiento), (D("30.00"), {}))
        self.assertEqual(self.efectivo().devoluciones, D("30.00"))

    def test_regresa_al_costo_con_que_salio_y_lo_dañado_no_regresa(self):
        hecha = self.vender(self.turno)
        p = hecha.venta.partidas.get()
        inventario.entrada(self.tornillo, self.tienda, 8, D("100"), usuario=self.gerente)
        nota = self.devolver(hecha, {p.pk: D("1")})
        movimiento = Movimiento.objects.get(pk=nota.partidas.get().movimiento["pk"])
        self.assertEqual((movimiento.costo_unitario, movimiento.destino), (D("60"), self.tienda))
        antes = self.existencia()
        otra = self.devolver(hecha, {p.pk: D("1")}, regresan={p.pk: D("0")})
        self.assertEqual((self.existencia(), otra.total), (antes, D("116.00")))

    def test_el_movimiento_no_se_revierte_por_fuera(self):
        hecha = self.vender(self.turno)
        nota = self.devolver(hecha)
        movimiento = Movimiento.objects.get(pk=nota.partidas.get().movimiento["pk"])
        with self.assertRaisesMessage(ValidationError, "nota de crédito"):
            inventario.revertir(movimiento, self.gerente, "Por fuera")

    def test_venta_de_turno_cerrado_sale_en_el_abierto_y_el_cerrado_no_cambia(self):
        hecha = self.vender(self.turno)
        pos.cerrar_turno(self.turno, self.cajero, {"01": "732"})
        self.turno.refresh_from_db()
        arqueo = consultas.corte_de(self.turno).esperado
        with self.assertRaises(pos.TurnoCerrado):
            self.devolver(hecha)
        nuevo = self.abrir("200")
        self.devolver(hecha)
        self.assertEqual(self.efectivo(nuevo).devoluciones, D("116.00"))
        self.assertEqual(self.efectivo(nuevo).esperado, D("84.00"))
        self.assertEqual(consultas.corte_de(self.turno).esperado, arqueo)

    def test_el_efectivo_tiene_que_estar_en_la_caja(self):
        hecha = self.vender(self.turno)
        pos.cerrar_turno(self.turno, self.cajero, {"01": "732"})
        nuevo = self.abrir("10")
        with self.assertRaises(ValidationError) as caso:
            self.devolver(hecha)
        self.assertIn("monto", caso.exception.message_dict)
        self.assertFalse(NotaCredito.objects.exists())
        self.assertEqual(self.existencia(), D("8"))
        nota = self.devolver(hecha, forma_pago="03")
        self.assertEqual(consultas.reembolsos_de(nota).get().forma_pago, "03")
        self.assertEqual(consultas.corte_de(nuevo).linea("03").esperado, D("-116.00"))

    def test_de_otra_caja_no(self):
        hecha = self.vender(self.turno)
        otra = pos.guardar_caja(self.supervisor, {"nombre": "Caja 2", "almacen": self.tienda, "cliente": self.publico})
        with self.assertRaisesMessage(ValidationError, "misma caja"):
            self.devolver(hecha, turno=self.abrir(caja=otra))

    def test_el_mismo_envio_devuelve_una_vez_aunque_el_turno_ya_cerro(self):
        hecha = self.vender(self.turno)
        p = hecha.venta.partidas.get()
        clave = uuid.uuid4()
        nota = self.devolver(hecha, {p.pk: D("1")}, clave=clave)
        otra = self.devolver(hecha, {p.pk: D("1")}, clave=clave)
        self.assertEqual((otra.pk, otra.repetida), (nota.pk, True))
        self.assertEqual(self.efectivo().devoluciones, D("116.00"))
        pos.cerrar_turno(self.turno, self.cajero, {"01": "616"})
        self.assertEqual(self.devolver(hecha, {p.pk: D("1")}, clave=clave).pk, nota.pk)
        with self.assertRaisesMessage(ValidationError, "ya se usó"):
            self.devolver(hecha, {p.pk: D("2")}, clave=clave)

    def test_mixta_sale_primero_por_la_de_mayor_monto(self):
        hecha = self.vender(self.turno, cobros=[Recibido("01", D("32")), Recibido("04", D("200"))])
        nota = self.devolver(hecha)
        self.assertEqual([(f.forma_pago, f.monto) for f in consultas.reembolsos_de(nota)], [("04", D("-116.00"))])
        p = hecha.venta.partidas.get()
        otra = self.devolver(hecha, {p.pk: D("1")})
        self.assertEqual(
            [(f.forma_pago, f.monto) for f in consultas.reembolsos_de(otra)], [("04", D("-84.00")), ("01", D("-32.00"))]
        )
        self.assertEqual(self.saldo(hecha), D("0"))
        self.assertEqual(self.efectivo().esperado, D("500"))
        self.assertEqual(consultas.corte_de(self.turno).linea("04").esperado, D("0"))

    def test_una_venta_facturada_lleva_la_referencia_a_la_nota(self):
        hecha = self.vender(self.turno)
        pos.marcar_facturadas([hecha], self.supervisor, "F-99")
        nota = self.devolver(hecha)
        self.assertEqual((nota.factura_origen, nota.estado_fiscal), ("F-99", "por_timbrar"))
        self.assertIn(nota, notas.por_timbrar())

    def test_con_devolucion_parcial_ya_no_se_cancela_ni_se_devuelve_entera(self):
        hecha = self.vender(self.turno)
        self.devolver(hecha)
        hecha.refresh_from_db()
        with self.assertRaisesMessage(ValidationError, "devoluciones parciales"):
            pos.cancelar_venta(hecha, self.supervisor, "Error")
        with self.assertRaisesMessage(ValidationError, "devoluciones parciales"):
            pos.devolver_venta(hecha, self.supervisor, "Error")
        self.assertEqual(self.existencia(), D("9"))

    def test_una_cancelada_o_devuelta_entera_no_devuelve_parte(self):
        hecha = self.vender(self.turno)
        pos.cancelar_venta(hecha, self.supervisor, "Error")
        hecha.refresh_from_db()
        with self.assertRaisesMessage(ValidationError, "ya estaba cancelada"):
            self.devolver(hecha)

    def test_la_nota_no_se_cancela_desde_ventas(self):
        nota = self.devolver(self.vender(self.turno))
        with self.assertRaisesMessage(TransicionInvalida, "es de pos"):
            notas.cancelar(nota, self.gerente, "No")


class ConReversosDesdePagosTests(DevolverParteBase):
    """Lo ya arreglado con reversos desde `pagos` (hallazgo del 2026-11-04) se respeta: ese dinero no sale otra vez."""

    def venta(self):
        return self.vender(self.turno, cobros=[Recibido("01", D("116")), Recibido("04", D("116"))])

    def cobro(self, hecha, forma):
        return Pago.objects.get(grupo__in=hecha.recibos.values("grupo"), forma_pago=forma, tipo__in=Tipo.positivos())

    def test_lo_que_pagos_revirtio_no_sale_otra_vez(self):
        hecha = self.venta()
        pagos.revertir(self.cobro(hecha, "01"), "Desde cobranza", self.supervisor)
        self.assertEqual(self.saldo(hecha), D("116.00"))
        nota = self.devolver(hecha)
        self.assertFalse(consultas.reembolsos_de(nota).exists())
        self.assertEqual(self.saldo(hecha), D("0"))
        self.assertEqual(self.efectivo().esperado, D("500"))
        self.assertEqual(self.existencia(), D("9"))

    def test_lo_que_falta_sale_por_la_forma_que_sigue_viva(self):
        hecha = self.venta()
        pagos.revertir(self.cobro(hecha, "01"), "Desde cobranza", self.supervisor)
        p = hecha.venta.partidas.get()
        nota = self.devolver(hecha, {p.pk: D("2")})
        self.assertEqual([(f.forma_pago, f.monto) for f in consultas.reembolsos_de(nota)], [("04", D("-116.00"))])
        self.assertEqual(self.efectivo().esperado, D("500"))
        self.assertEqual(consultas.corte_de(self.turno).linea("04").esperado, D("0"))
        self.assertEqual(self.saldo(hecha), D("0"))

    def test_revertida_toda_no_sale_nada_y_el_saldo_baja(self):
        hecha = self.venta()
        pagos.revertir(self.cobro(hecha, "01"), "x", self.supervisor)
        pagos.revertir(self.cobro(hecha, "04"), "x", self.supervisor)
        nota = self.devolver(hecha)
        self.assertFalse(consultas.reembolsos_de(nota).exists())
        self.assertEqual(self.saldo(hecha), D("116.00"))

    def test_un_reverso_del_reembolso_vuelve_al_corte_y_cierra_cuadrado(self):
        hecha = self.vender(self.turno)
        nota = self.devolver(hecha)
        pagos.revertir(consultas.reembolsos_de(nota).get(), "Se capturó mal", self.supervisor)
        self.assertEqual(self.efectivo().esperado, D("732"))
        pos.cerrar_turno(self.turno, self.cajero, {"01": "732"})
        self.turno.refresh_from_db()
        corte_cerrado = consultas.corte_de(self.turno)
        self.assertEqual((corte_cerrado.esperado, corte_cerrado.diferencia), (D("732"), D("0")))

    def test_reverso_desde_pagos_con_el_turno_cerrado_queda_como_ajuste(self):
        hecha = self.vender(self.turno)
        nota = self.devolver(hecha)
        pos.cerrar_turno(self.turno, self.cajero, {"01": "616"})
        self.turno.refresh_from_db()
        pagos.revertir(consultas.reembolsos_de(nota).get(), "Tarde", self.supervisor)
        self.assertEqual(consultas.corte_de(self.turno).esperado, D("616"))
        self.assertEqual(consultas.ajustes_fuera_de_turno(self.turno).count(), 1)


class AccionesTests(DevolverParteBase):
    def correr(self, nombre, usuario, datos):
        return acciones.ejecutar(nombre, usuario, datos, via="mcp")

    def entrada(self, hecha, cantidad="1", **extra):
        p = hecha.venta.partidas.first()
        return {
            "id": hecha.pk, "lineas": [{"partida": p.pk, "cantidad": cantidad}], "motivo": "No le quedó",
            "clave": str(uuid.uuid4()), **extra,
        }  # fmt: skip

    def test_camino_feliz_con_evento_y_reenvio_sin_evento(self):
        hecha = self.vender(self.turno)
        datos = self.entrada(hecha)
        hecho = self.correr("pos.devolver_parcial", self.supervisor, datos)
        ejecucion = Ejecucion.objects.get(pk=hecho.ejecucion)
        self.assertEqual((ejecucion.via, ejecucion.resultado), ("mcp", Resultado.OK))
        self.assertEqual(Evento.objects.get(ejecucion=ejecucion).nombre, "pos.devolucion_parcial")
        self.assertEqual((hecho.valor["total"], hecho.valor["reembolso"][0]["monto"]), ("116.00", "116.00"))
        otra = self.correr("pos.devolver_parcial", self.supervisor, datos)
        self.assertEqual(otra.valor["id"], hecho.valor["id"])
        self.assertFalse(Evento.objects.filter(ejecucion_id=otra.ejecucion).exists())
        self.assertEqual(NotaCredito.objects.count(), 1)

    def test_el_cajero_no_devuelve(self):
        hecha = self.vender(self.turno)
        with self.assertRaises(acciones.SinPermiso):
            self.correr("pos.devolver_parcial", self.cajero, self.entrada(hecha))
        self.assertFalse(NotaCredito.objects.exists())

    def test_rechaza_float_y_partida_repetida(self):
        hecha = self.vender(self.turno)
        with self.assertRaises(acciones.ErrorDeAccion):
            self.correr("pos.devolver_parcial", self.supervisor, self.entrada(hecha, 1.5))
        datos = self.entrada(hecha)
        datos["lineas"] *= 2
        with self.assertRaises(acciones.ReglaDeNegocio):
            self.correr("pos.devolver_parcial", self.supervisor, datos)

    def test_regresa_por_accion(self):
        hecha = self.vender(self.turno)
        datos = self.entrada(hecha)
        datos["lineas"][0]["regresa"] = "0"
        self.correr("pos.devolver_parcial", self.supervisor, datos)
        self.assertEqual(self.existencia(), D("8"))

    def test_calcular_dice_lo_mismo_y_no_guarda(self):
        hecha = self.vender(self.turno)
        p = hecha.venta.partidas.get()
        datos = {"id": hecha.pk, "lineas": [{"partida": p.pk, "cantidad": "1"}]}
        hecho = self.correr("pos.calcular_devolucion", self.mirador, datos)
        self.assertEqual(hecho.valor["total_nota"], "116.00")
        self.assertEqual(hecho.valor["formas"], [{"forma": "01", "monto": "116.00"}])
        self.assertFalse(NotaCredito.objects.exists())

    def test_la_venta_dice_lo_devuelto_y_lo_que_queda(self):
        hecha = self.vender(self.turno)
        self.devolver(hecha)
        valor = self.correr("pos.venta", self.mirador, {"id": hecha.pk}).valor
        self.assertEqual(valor["acreditado"], "116.00")
        self.assertEqual(D(valor["lineas_devolvibles"][0]["disponible"]), D("1"))
        self.assertEqual(valor["notas_credito"][0]["reembolso"][0]["monto"], "116.00")


class PantallaTests(DevolverParteBase):
    def url(self, hecha):
        return reverse("djangom_pos:devolver_parte", args=[hecha.pk])

    def test_get_y_post_devuelven(self):
        hecha = self.vender(self.turno)
        p = hecha.venta.partidas.get()
        self.client.force_login(self.supervisor)
        pagina = self.client.get(self.url(hecha))
        self.assertContains(pagina, f'name="cantidad_{p.pk}"')
        self.assertContains(pagina, "data-confirmar")
        datos = {f"cantidad_{p.pk}": "1", "motivo": "Mal", "forma_pago": "", "clave": pagina.context["clave"]}
        respuesta = self.client.post(self.url(hecha), datos)
        self.assertRedirects(respuesta, reverse("djangom_pos:venta", args=[hecha.pk]))
        self.assertEqual(NotaCredito.objects.count(), 1)
        self.client.post(self.url(hecha), datos)
        self.assertEqual(NotaCredito.objects.count(), 1)
        detalle = self.client.get(reverse("djangom_pos:venta", args=[hecha.pk]))
        self.assertContains(detalle, "Notas de crédito")
        self.assertNotContains(detalle, "Devolver toda la venta")

    def test_error_vuelve_a_la_pantalla_con_lo_capturado(self):
        hecha = self.vender(self.turno)
        p = hecha.venta.partidas.get()
        self.client.force_login(self.supervisor)
        respuesta = self.client.post(
            self.url(hecha), {f"cantidad_{p.pk}": "9", "motivo": "Mal", "clave": str(uuid.uuid4())}
        )
        self.assertEqual(respuesta.status_code, 400)
        self.assertContains(respuesta, "por acreditar", status_code=400)
        self.assertContains(respuesta, 'value="9"', status_code=400)

    def test_el_cajero_no_entra_y_lo_devuelto_no_se_ofrece(self):
        hecha = self.vender(self.turno)
        self.client.force_login(self.cajero)
        self.assertEqual(self.client.get(self.url(hecha)).status_code, 403)
        p = hecha.venta.partidas.get()
        self.devolver(hecha, {p.pk: D("2")})
        self.client.force_login(self.supervisor)
        self.assertRedirects(self.client.get(self.url(hecha)), reverse("djangom_pos:venta", args=[hecha.pk]))

    def test_las_vistas_escriben_por_el_ejecutor(self):
        from djangom.acciones import paridad

        self.assertEqual(paridad.escrituras_directas(Path(vistas.__file__), pos), [])


@skipUnless(_admite_hilos("hilos"), "La base «hilos» tiene que ser Postgres o SQLite en archivo para correr hilos.")
@override_settings(DATABASE_ROUTERS=["tests.test_inventario_hilos.TodoAHilos"], DJANGOM=AJUSTES_POS)
class ConcurrenciaTest(TransactionTestCase):
    databases = {"hilos"}
    a_la_vez = test_inventario_hilos.ConcurrenciaTest.a_la_vez

    def setUp(self):
        self.usuario = get_user_model().objects.create_user("cajero", password="x")
        self.tienda = Almacen.objects.create(nombre="Tienda", clave="T1")
        self.publico = Contacto.objects.create(nombre="Público en general")
        self.pieza = Producto.objects.create(codigo="P-1", nombre="Pieza", precio=D("100"), iva="0")
        inventario.entrada(self.pieza, self.tienda, 10, D("60"), usuario=self.usuario)
        self.caja = Caja.objects.create(nombre="Caja 1", almacen=self.tienda, cliente=self.publico)
        self.turno = pos.abrir_turno(self.caja, self.usuario, "1000")
        self.hecha = pos.vender(
            self.turno, self.usuario, [pos.Linea(self.pieza, D("3"))], [Recibido("01", D("300"))], clave=uuid.uuid4()
        )
        self.partida = self.hecha.venta.partidas.get()

    def devolver(self, cantidad, clave=None):
        def tarea():
            return pos.devolver_parcial(
                self.hecha, self.usuario, {self.partida.pk: D(cantidad)}, "Regresa", clave=clave or uuid.uuid4()
            )

        return tarea

    def emitir(self, cantidad):
        def tarea():
            return notas.emitir(self.hecha.venta, self.usuario, {self.partida.pk: D(cantidad)}, "Regresa", reservar=False)

        return tarea

    def test_dos_a_la_vez_no_devuelven_de_mas(self):
        resultados, errores = self.a_la_vez([self.devolver("2"), self.devolver("2")])
        self.assertEqual((len(resultados), len(errores)), (1, 1), errores)
        self.assertIsInstance(errores[0], ValidationError)
        self.assertEqual(NotaCredito.objects.count(), 1)
        self.assertEqual(inventario.existencia(self.pieza, self.tienda), D("9"))
        self.assertEqual(consultas.corte_de(self.turno).linea("01").esperado, D("1100"))
        self.assertEqual(Venta.objects.get().acreditado, D("200.00"))

    def test_notas_directas_a_la_vez_no_pasan_de_lo_vendido(self):
        resultados, errores = self.a_la_vez([self.emitir("1") for _ in range(5)])
        self.assertEqual((len(resultados), len(errores)), (3, 2), errores)
        self.assertEqual(Venta.objects.get().acreditado, D("300.00"))
        self.assertEqual(inventario.existencia(self.pieza, self.tienda), D("10"))

    def test_el_doble_envio_devuelve_una_vez(self):
        clave = uuid.uuid4()
        resultados, errores = self.a_la_vez([self.devolver("1", clave) for _ in range(4)])
        self.assertEqual((len(resultados), errores), (4, []))
        self.assertEqual(sum(1 for r in resultados if not r.repetida), 1)
        self.assertEqual(NotaCredito.objects.count(), 1)
        self.assertEqual(Pago.objects.filter(tipo=Tipo.DEVOLUCION).count(), 1)
        self.assertEqual(inventario.existencia(self.pieza, self.tienda), D("8"))
