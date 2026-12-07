"""djangom.pos: hallazgos de la revisión de dinero del 2026-11-06. Tipo de cambio en la devolución, regla del efectivo en
las tres salidas, totales por moneda, caja inactiva y topes de monto en las acciones."""

import uuid

from django.core.exceptions import ValidationError
from django.test import override_settings
from django.urls import reverse

from djangom import acciones
from djangom.catalogo.models import ListaPrecios, PrecioEnLista
from djangom.comisiones.fuente_cobros import base_sin_impuestos
from djangom.inventario import servicios as inventario
from djangom.inventario.models import Reserva
from djangom.pagos.models import Pago, Tipo
from djangom.pos import consultas
from djangom.pos import servicios as pos
from djangom.pos.corte import Recibido
from djangom.pos.models import EstadoMostrador, TipoMovimiento
from djangom.ventas import notas
from djangom.ventas import servicios as ventas
from tests.pos_base import AJUSTES_POS, Base, D
from tests.ventas_base import partida, producto


class CajaEnDolares(Base):
    def caja_usd(self, *otros):
        lista = ListaPrecios.objects.create(nombre="Dólares", moneda="USD")
        precios = [(self.tornillo, "100"), (self.libro, "50"), *otros]
        PrecioEnLista.objects.bulk_create([PrecioEnLista(lista=lista, producto=p, precio=D(c)) for p, c in precios])
        return pos.guardar_caja(self.supervisor, {
            "nombre": "Caja USD", "almacen": self.tienda, "cliente": self.publico, "moneda": "USD", "lista": lista,
        })  # fmt: skip


class TipoDeCambioTests(CajaEnDolares):
    """Venta en USD a 18: lo devuelto revierte la base de comisión al mismo tipo de cambio con que entró."""

    def setUp(self):
        self.pieza = producto("V-20", "20", nombre="Pieza de veinte", tipo="servicio", inventariable=False, iva="0")
        self.turno = self.abrir(caja=self.caja_usd((self.pieza, "20")))

    def vender_usd(self):
        return self.vender(
            self.turno, [pos.Linea(self.pieza, D("5"))], [Recibido("01", D("100"))], tipo_cambio=D("18")
        )

    def test_dorado_devolucion_parcial_sin_iva(self):
        hecha = self.vender_usd()
        partida_venta = hecha.venta.partidas.get()
        self.assertEqual(base_sin_impuestos(Pago.objects.get(venta=hecha.venta, tipo=Tipo.LIQUIDACION)), D("1800.00"))
        pos.devolver_parcial(hecha, self.supervisor, {partida_venta.pk: D("2")}, "No le quedó", clave=uuid.uuid4())
        devolucion = Pago.objects.get(venta=hecha.venta, tipo=Tipo.DEVOLUCION)
        self.assertEqual((devolucion.monto, devolucion.moneda, devolucion.tipo_cambio), (D("-40"), "USD", D("18")))
        self.assertEqual(base_sin_impuestos(devolucion), D("-720.00"))

    def test_dorado_devolucion_parcial_con_iva(self):
        hecha = self.vender(self.turno, tipo_cambio=D("18"), cobros=[Recibido("01", D("232"))])
        partida_venta = hecha.venta.partidas.get()
        pos.devolver_parcial(hecha, self.supervisor, {partida_venta.pk: D("1")}, "No le quedó", clave=uuid.uuid4())
        devolucion = Pago.objects.get(venta=hecha.venta, tipo=Tipo.DEVOLUCION)
        self.assertEqual(base_sin_impuestos(devolucion), D("-1800.00"))

    def test_dorado_devolucion_total(self):
        hecha = self.vender_usd()
        pos.devolver_venta(hecha, self.supervisor, "Regresó")
        devolucion = Pago.objects.get(venta=hecha.venta, tipo=Tipo.DEVOLUCION)
        self.assertEqual(devolucion.tipo_cambio, D("18"))
        self.assertEqual(base_sin_impuestos(devolucion), D("-1800.00"))


class EfectivoTests(Base):
    """La misma regla en las tres salidas de dinero: no sale más efectivo del que debe haber en la caja."""

    def setUp(self):
        self.turno = self.abrir("0")
        self.hecha = self.vender(self.turno)
        pos.registrar_movimiento(self.turno, self.cajero, TipoMovimiento.RETIRO, "200", "A la bóveda")

    def sin_cambios(self):
        self.hecha.refresh_from_db()
        self.assertEqual(self.hecha.estado, EstadoMostrador.VIGENTE)
        self.assertEqual(consultas.corte_de(self.turno).linea("01").esperado, D("32"))
        self.assertEqual(self.existencia(), D("8"))

    def test_devolver_toda_no_deja_el_efectivo_en_negativo(self):
        with self.assertRaises(ValidationError) as caso:
            pos.devolver_venta(self.hecha, self.supervisor, "Regresó")
        self.assertIn("monto", caso.exception.message_dict)
        self.sin_cambios()

    def test_cancelar_no_deja_el_efectivo_en_negativo(self):
        with self.assertRaises(ValidationError) as caso:
            pos.cancelar_venta(self.hecha, self.supervisor, "Mal")
        self.assertIn("monto", caso.exception.message_dict)
        self.sin_cambios()

    def test_en_otra_forma_si_sale(self):
        pos.devolver_venta(self.hecha, self.supervisor, "Regresó", forma_pago="03")
        self.assertEqual(consultas.corte_de(self.turno).linea("01").esperado, D("32"))

    def test_con_efectivo_justo_sale_y_queda_en_cero(self):
        pos.registrar_movimiento(self.turno, self.cajero, TipoMovimiento.ENTRADA, "200", "De la bóveda")
        pos.devolver_venta(self.hecha, self.supervisor, "Regresó")
        self.assertEqual(consultas.corte_de(self.turno).linea("01").esperado, D("0"))

    def test_lo_cobrado_con_tarjeta_se_cancela_sin_mirar_el_efectivo(self):
        tarjeta = self.vender(self.turno, cobros=[Recibido("04", D("232"))])
        pos.cancelar_venta(tarjeta, self.supervisor, "Mal")
        self.assertEqual(consultas.corte_de(self.turno).linea("01").esperado, D("32"))


class TotalesPorMonedaTests(CajaEnDolares):
    def setUp(self):
        self.turno = self.abrir()
        self.vender(self.turno)
        self.turno_usd = self.abrir(caja=self.caja_usd())
        self.vender(self.turno_usd, [pos.Linea(self.libro, D("2"))], [Recibido("01", D("100"))], tipo_cambio=D("18"))

    def correr(self, nombre, datos, usuario=None):
        return acciones.ejecutar(nombre, usuario or self.mirador, datos, via="mcp").valor

    def test_no_suma_pesos_con_dolares(self):
        totales = consultas.totales_de(consultas.ventas_de(self.mirador))
        self.assertEqual(list(totales), ["MXN", "USD"])
        self.assertEqual((totales["MXN"]["total"], totales["USD"]["total"]), (D("232"), D("100")))
        self.assertEqual((totales["MXN"]["traslados"], totales["USD"]["traslados"]), (D("32"), D("0")))

    def test_la_accion_los_separa(self):
        hoy = f"{consultas.ventas_de(self.mirador).first().venta.fecha:%Y-%m}"
        totales = self.correr("pos.ventas", {"mes": hoy})["totales"]
        self.assertEqual((totales["MXN"]["total"], totales["USD"]["total"]), ("232.00", "100.00"))
        turno = self.correr("pos.turno", {"id": self.turno_usd.pk})
        self.assertEqual(turno["totales"]["USD"]["total"], "100.00")
        self.assertEqual(list(turno["totales"]), ["USD"])

    def test_la_pantalla_los_separa(self):
        self.client.force_login(self.mirador)
        texto = self.client.get(reverse("djangom_pos:ventas")).content.decode()
        self.assertIn("Total sin canceladas en MXN", texto)
        self.assertIn("Total sin canceladas en USD", texto)
        self.assertNotIn("$332.00", texto)

    def test_el_excel_los_separa(self):
        tabla = consultas.tabla_ventas(consultas.ventas_de(self.mirador))
        self.assertIsNone(tabla.totales)
        pie = {f["moneda"]: f["total"] for f in tabla.filas if f["folio"].startswith("Total")}
        self.assertEqual(pie, {"MXN": D("232"), "USD": D("100")})

    def test_las_formas_de_cada_venta_son_de_su_moneda(self):
        filas = consultas.ventas_de(self.mirador)
        por_moneda = {m.venta.moneda: consultas.formas_de([m])[m.pk] for m in filas}
        self.assertEqual(por_moneda, {"MXN": {"01": D("232")}, "USD": {"01": D("100")}})


class UnaSolaMonedaTests(Base):
    """Un CRM con una sola moneda ve lo mismo que antes en la pantalla y el Excel; en la acción hay un nivel más."""

    def test_pantalla_y_excel(self):
        self.vender(self.abrir())
        self.client.force_login(self.mirador)
        texto = self.client.get(reverse("djangom_pos:ventas")).content.decode()
        self.assertIn("Total sin canceladas<", texto)
        self.assertNotIn("Total sin canceladas en", texto)
        self.assertNotIn(">$232.00 MXN<", texto)
        tabla = consultas.tabla_ventas(consultas.ventas_de(self.mirador))
        self.assertEqual(tabla.totales["total"], D("232"))
        self.assertEqual(len(tabla.filas), 1)

    def test_sin_ventas_sigue_en_cero(self):
        tabla = consultas.tabla_ventas(consultas.ventas_de(self.mirador))
        self.assertEqual(tabla.totales["total"], D("0"))
        self.assertEqual(consultas.totales_de(consultas.ventas_de(self.mirador)), {})


class CajaInactivaTests(Base):
    def setUp(self):
        self.turno = self.abrir()
        self.clave = uuid.uuid4()
        self.hecha = self.vender(self.turno, clave=self.clave)
        self.otra = self.vender(self.turno)
        pos.guardar_caja(self.supervisor, {"activa": False}, self.caja)

    def test_no_vende(self):
        antes = Pago.objects.count()
        with self.assertRaisesMessage(ValidationError, "inactiva"):
            self.vender(self.turno)
        self.assertEqual(Pago.objects.count(), antes)
        self.assertEqual(self.existencia(), D("6"))

    def test_el_reenvio_de_una_venta_hecha_no_falla(self):
        self.assertTrue(self.vender(self.turno, clave=self.clave).repetida)

    def test_se_puede_cuadrar(self):
        partida_venta = self.hecha.venta.partidas.get()
        pos.devolver_parcial(self.hecha, self.supervisor, {partida_venta.pk: D("1")}, "No le quedó", clave=uuid.uuid4())
        pos.devolver_venta(self.otra, self.supervisor, "Regresó")
        esperado = consultas.corte_de(self.turno).linea("01").esperado
        pos.cerrar_turno(self.turno, self.cajero, {"01": esperado})
        self.turno.refresh_from_db()
        self.assertFalse(self.turno.abierto)


TOPE = {**AJUSTES_POS, "ACCIONES_AGENTES": {"ver": ["*"], "mover": ["*"], "topes": {"pos.*": {"monto_operacion": "1000"}}}}


@override_settings(DJANGOM=TOPE)
class TopesTests(Base):
    def correr(self, nombre, datos, usuario=None):
        return acciones.ejecutar(nombre, usuario or self.cajero, datos, via="mcp")

    def test_abrir_turno_declara_el_fondo(self):
        with self.assertRaisesMessage(acciones.TopeExcedido, "tope por operación"):
            self.correr("pos.abrir_turno", {"caja": self.caja.pk, "fondo": "1000.01"})
        self.assertEqual(self.correr("pos.abrir_turno", {"caja": self.caja.pk, "fondo": "1000"}).valor["fondo"], "1000.00")

    def test_el_movimiento_declara_su_monto(self):
        turno = self.abrir("5000")
        datos = {"turno": turno.pk, "tipo": "retiro", "motivo": "A la bóveda"}
        with self.assertRaisesMessage(acciones.TopeExcedido, "tope por operación"):
            self.correr("pos.registrar_movimiento", {**datos, "monto": "1000.01"})
        self.assertEqual(self.correr("pos.registrar_movimiento", {**datos, "monto": "1000"}).valor["monto"], "1000.00")

    def test_lo_que_no_declara_monto_sigue_cerrado(self):
        """`vender` lleva lo recibido, no lo cobrado: con cambio en efectivo el agente manda más de lo que se cobra."""
        turno = self.abrir()
        datos = {"turno": turno.pk, "clave": str(uuid.uuid4()), "lineas": [{"codigo": "T-1", "cantidad": "1"}],
                 "cobros": [{"forma": "01", "monto": "116"}]}  # fmt: skip
        with self.assertRaisesMessage(acciones.TopeExcedido, "no declara su monto"):
            self.correr("pos.vender", datos)


class RegresaConInventarioTests(Base):
    """Lo que nunca salió no entra al almacén: 3 de 5 entregadas."""

    def setUp(self):
        venta = ventas.guardar_borrador(None, self.vendedor, {"cliente": self.publico}, [partida(self.tornillo, "5")])
        self.venta = ventas.aceptar(venta, self.vendedor, reservar=False)
        self.p = self.venta.partidas.get()
        ventas.registrar_entrega(self.venta, self.vendedor, {self.p.pk: D("3")}, almacen_id=self.tienda.pk, reservar=False)
        self.venta.refresh_from_db()

    def test_nota_de_lo_no_entregado_no_mueve_el_almacen(self):
        self.assertEqual(self.existencia(), D("7"))
        nota = notas.emitir(self.venta, self.gerente, {self.p.pk: D("2")}, "Ya no lo quiere", reservar=False)
        self.assertEqual(nota.partidas.get().regresa, D("0"))
        self.assertEqual(self.existencia(), D("7"))

    def test_cancelar_la_nota_de_una_venta_que_no_aparta_no_aparta(self):
        """Hallazgo del consejo del 2026-11-06: cancelar reservaba siempre, aunque la nota se emitió con `reservar=False`."""
        nota = notas.emitir(self.venta, self.gerente, {self.p.pk: D("1")}, "Ya no lo quiere", reservar=False)
        notas.cancelar(nota, self.gerente, "Error de captura", reservar=False)
        self.assertFalse(Reserva.objects.exists())

    def test_cancelar_la_nota_de_una_venta_que_aparta_vuelve_a_apartar(self):
        inventario.entrada(self.tornillo, self.central, 5, D("60"), usuario=self.gerente)
        nota = notas.emitir(self.venta, self.gerente, {self.p.pk: D("1")}, "Ya no lo quiere")
        notas.cancelar(nota, self.gerente, "Error de captura")
        self.assertEqual(Reserva.objects.get(activa=True).cantidad, D("2"))

    def test_nota_que_pasa_de_lo_no_entregado_regresa_el_resto(self):
        nota = notas.emitir(self.venta, self.gerente, {self.p.pk: D("3")}, "Regresó una", reservar=False)
        self.assertEqual(nota.partidas.get().regresa, D("1"))
        self.assertEqual(self.existencia(), D("8"))
