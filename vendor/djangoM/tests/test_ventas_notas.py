"""djangom.ventas: notas de crédito. Casos dorados del prorrateo y lo que la nota le hace al saldo, a las entregas y a la
organización. Nuevo, sin origen: devolver una parte era devolver todo y volver a vender (decisión del usuario, 2026-11-05)."""

import uuid
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, override_settings
from django.utils import timezone

from djangom import acciones, contexto, permisos
from djangom.acciones import paridad
from djangom.acciones.models import Ejecucion, Evento, Resultado
from djangom.catalogo.models import Producto
from djangom.pagos import saldos
from djangom.pagos import servicios as pagos
from djangom.pagos.models import Tipo
from djangom.pos import vistas as vistas_pos
from djangom.ventas import acciones_notas, notas, servicios, vistas, vistas_captura
from djangom.ventas.calculo_nota import (
    RETENCION,
    TRASLADO,
    Impuesto,
    Renglon,
    Totales,
    acumular,
    calcular_nota,
    prorratear,
)
from djangom.ventas.models import Estado, EstadoFiscalNota, EstadoNota, NotaCredito
from djangom.ventas.servicios import TransicionInvalida
from tests.organizacion_base import DosOrganizaciones
from tests.pagos_base import AJUSTES_PAGOS, Base, D, partida


def renglon(cantidad, importe, descuento="0", iva=None, base=None, retencion=None) -> Renglon:
    impuestos = []
    neta = D(importe) - D(descuento) if base is None else D(base)
    if iva is not None:
        impuestos.append(Impuesto(TRASLADO, "002", "Tasa", "0.160000", neta, D(iva)))
    if retencion is not None:
        impuestos.append(Impuesto(RETENCION, "001", "Tasa", "0.100000", neta, D(retencion)))
    return Renglon(D(cantidad), D(importe), D(descuento), tuple(impuestos))


def devolver_de_a_poco(vendido: Renglon, cantidades) -> list[Renglon]:
    hechas: list[Renglon] = []
    for cantidad in cantidades:
        hechas.append(prorratear(vendido, acumular(hechas), D(cantidad)))
    return hechas


class ProrrateoDorado(SimpleTestCase):
    def test_un_tercio_tres_veces_llega_al_total_sin_centavos(self):
        # 3 × $33.33 = $99.99; IVA 16 % = $16.00; total $115.99. Una por una: 38.66 + 38.67 + 38.66.
        vendido = renglon("3", "99.99", iva="16.00")
        hechas = devolver_de_a_poco(vendido, ["1", "1", "1"])
        self.assertEqual([r.importe for r in hechas], [D("33.33")] * 3)
        self.assertEqual([r.traslados for r in hechas], [D("5.33"), D("5.34"), D("5.33")])
        self.assertEqual([r.total for r in hechas], [D("38.66"), D("38.67"), D("38.66")])
        self.assertEqual(sum(r.total for r in hechas), D("115.99"))

    def test_descuento_e_impuesto_se_prorratean_cada_uno(self):
        # 7 × $14.29 = $100.03, 10 % = $10.00, base $90.03, IVA $14.40, total $104.43.
        vendido = renglon("7", "100.03", "10.00", iva="14.40")
        r = prorratear(vendido, Renglon(), D("3"))
        self.assertEqual(
            (r.importe, r.descuento, r.impuestos[0].base, r.traslados, r.total),
            (D("42.87"), D("4.29"), D("38.58"), D("6.17"), D("44.75")),
        )

    def test_cualquier_reparto_cierra_exacto(self):
        vendido = renglon("7", "100.03", "10.00", iva="14.40")
        for cantidades in (["1"] * 7, ["2", "2", "3"], ["6.5", "0.5"], ["0.3333", "6.6667"], ["7"]):
            with self.subTest(cantidades=cantidades):
                hechas = devolver_de_a_poco(vendido, cantidades)
                self.assertEqual(sum(r.total for r in hechas), D("104.43"))
                self.assertEqual(sum(r.descuento for r in hechas), D("10.00"))
                self.assertEqual(sum(r.traslados for r in hechas), D("14.40"))
                self.assertTrue(all(r.total >= 0 for r in hechas))

    def test_retencion_resta_y_tambien_cierra(self):
        # Honorarios: $10,000 + IVA $1,600 − ISR $1,000 = $10,600, en tres partes.
        vendido = renglon("3", "10000.00", iva="1600.00", retencion="1000.00")
        hechas = devolver_de_a_poco(vendido, ["1", "1", "1"])
        self.assertEqual([r.total for r in hechas], [D("3533.33"), D("3533.34"), D("3533.33")])
        self.assertEqual(sum(r.retenciones for r in hechas), D("1000.00"))

    def test_exento_sigue_sin_importe(self):
        vendido = Renglon(D("2"), D("60.00"), D("0"), (Impuesto(TRASLADO, "002", "Exento", "", D("60.00"), None),))
        r = prorratear(vendido, Renglon(), D("1"))
        self.assertEqual((r.impuestos[0].importe, r.impuestos[0].base, r.total), (None, D("30.00"), D("30.00")))

    def test_no_se_pasa_de_lo_vendido(self):
        vendido = renglon("2", "100.00")
        with self.assertRaisesMessage(ValidationError, "Solo quedan 0.5 por acreditar"):
            prorratear(vendido, renglon("1.5", "75.00"), D("1"))

    def test_sin_decimales_en_una_moneda_que_no_los_lleva(self):
        hechas = []
        vendido = renglon("3", "100")
        for _ in range(3):
            hechas.append(prorratear(vendido, acumular(hechas), D("1"), decimales=0))
        self.assertEqual([r.importe for r in hechas], [D("33"), D("34"), D("33")])


class DocumentoDorado(SimpleTestCase):
    def test_la_nota_que_cierra_toma_los_totales_de_la_venta(self):
        # Redondeo por documento: las partidas suman un centavo más que la venta. El último impuesto lo absorbe.
        vendidos = {1: renglon("1", "10.00", iva="1.60"), 2: renglon("1", "10.00", iva="1.60")}
        documento = Totales(D("20.00"), D("0"), D("3.19"), D("0"), D("23.19"))
        nota = calcular_nota(vendidos, {}, {1: D("1"), 2: D("1")}, documento=documento, acreditado=Totales())
        self.assertEqual(nota.totales, documento)
        self.assertEqual((nota.renglones[1].traslados, nota.renglones[2].traslados), (D("1.60"), D("1.59")))

    def test_la_que_no_cierra_no_pasa_de_lo_que_queda(self):
        vendidos = {1: renglon("1", "10.00", iva="1.60"), 2: renglon("1", "10.00", iva="1.60")}
        documento = Totales(D("20.00"), D("0"), D("3.19"), D("0"), D("11.00"))
        nota = calcular_nota(vendidos, {}, {1: D("1")}, documento=documento, acreditado=Totales())
        self.assertEqual(nota.totales.total, D("11.00"))

    def test_una_cantidad_que_solo_alcanza_a_la_retencion_se_rechaza(self):
        vendidos = {1: renglon("1000", "1.00", iva="0.00", retencion="10.00")}
        with self.assertRaises(ValidationError) as caso:
            calcular_nota(vendidos, {}, {1: D("1")}, documento=Totales(), acreditado=Totales())
        self.assertIn("cantidad_1", caso.exception.message_dict)


class NotasBase(Base):
    def pagada(self, partidas=None, *, entregar=True):
        pedido = self.pedido(partidas or [partida(self.libro, "4")])
        if entregar:
            servicios.registrar_entrega(pedido, self.vendedor, {p.pk: p.cantidad for p in pedido.partidas.all()})
            pedido.refresh_from_db()
        pagos.registrar_cobro(
            self.cliente, pedido.total, documentos=[(pedido, pedido.total)], forma_pago="01", usuario=self.gerente
        )
        return pedido

    def emitir(self, venta, cantidades=None, **extra):
        p = venta.partidas.first()
        return notas.emitir(venta, self.gerente, cantidades or {p.pk: D("1")}, extra.pop("motivo", "Se devolvió"), **extra)


class EmitirTests(NotasBase):
    def test_copia_de_la_venta_folio_y_lineas(self):
        venta = self.pedido(
            [partida(self.tornillo, "3", "100", descuento_porcentaje=D("10"))], moneda="USD", tipo_cambio=D("18")
        )
        nota = self.emitir(venta)
        self.assertTrue(nota.folio.startswith("NC-"))
        self.assertEqual((nota.moneda, nota.tipo_cambio, nota.estado, nota.estado_fiscal),
                         ("USD", D("18"), EstadoNota.VIGENTE, EstadoFiscalNota.POR_TIMBRAR))  # fmt: skip
        # $100 − 10 % = $90 + IVA $14.40 = $104.40 por pieza.
        self.assertEqual((nota.subtotal, nota.descuento, nota.traslados, nota.total),
                         (D("100.00"), D("10.00"), D("14.40"), D("104.40")))  # fmt: skip
        linea = nota.partidas.get()
        self.assertEqual((linea.cantidad, linea.total), (D("1"), D("104.40")))
        self.assertEqual(linea.impuestos[0]["impuesto"], "002")
        venta.refresh_from_db()
        self.assertEqual((venta.total, venta.acreditado), (D("313.20"), D("104.40")))

    def test_devolver_en_varias_veces_sobre_una_venta_real_cierra_el_saldo(self):
        venta = self.pagada([partida(self.tornillo, "3", D("33.33"))])
        p = venta.partidas.get()
        self.assertEqual(venta.total, D("115.99"))
        totales = [self.emitir(venta, {p.pk: D("1")}).total for _ in range(3)]
        self.assertEqual(totales, [D("38.66"), D("38.67"), D("38.66")])
        venta.refresh_from_db()
        self.assertEqual(venta.acreditado, venta.total)
        self.assertEqual(saldos.saldo_de(venta), -venta.total)
        pagos.registrar_devolucion(self.cliente, venta.total, documento=venta, forma_pago="01", usuario=self.gerente)
        self.assertEqual(saldos.saldo_de(venta), D("0"))

    def test_no_se_acredita_de_mas_por_linea(self):
        venta = self.pedido([partida(self.libro, "2"), partida(self.tornillo, "1")])
        libro, tornillo = venta.partidas.all()
        self.emitir(venta, {libro.pk: D("1.5")})
        with self.assertRaises(ValidationError) as caso:
            self.emitir(venta, {libro.pk: D("0.6"), tornillo.pk: D("1")})
        self.assertEqual(list(caso.exception.message_dict), [f"cantidad_{libro.pk}"])
        self.assertEqual(NotaCredito.objects.count(), 1)
        venta.refresh_from_db()
        self.assertEqual(venta.acreditado, D("75.00"))

    def test_reglas_de_entrada(self):
        venta = self.pedido()
        p = venta.partidas.get()
        ajena = self.pedido().partidas.get()
        casos = [
            ({ajena.pk: D("1")}, {}, f"cantidad_{ajena.pk}"),
            ({p.pk: D("-1")}, {}, f"cantidad_{p.pk}"),
            ({p.pk: "abc"}, {}, f"cantidad_{p.pk}"),
            ({p.pk: D("1")}, {"motivo": " "}, "motivo"),
            ({p.pk: D("1")}, {"fecha": timezone.localdate() + timedelta(days=1)}, "fecha"),
            ({p.pk: D("1")}, {"fecha": timezone.localdate() - timedelta(days=1)}, "fecha"),
        ]
        for cantidades, extra, llave in casos:
            with self.subTest(llave=llave), self.assertRaises(ValidationError) as caso:
                self.emitir(venta, cantidades, **extra)
            self.assertIn(llave, caso.exception.message_dict)
        with self.assertRaisesMessage(ValidationError, "al menos una partida"):
            self.emitir(venta, {p.pk: D("0")})
        self.assertFalse(NotaCredito.objects.exists())

    def test_solo_un_pedido_lleva_notas(self):
        borrador = self.venta()
        with self.assertRaises(TransicionInvalida):
            self.emitir(borrador)
        cancelada = servicios.cancelar(self.pedido(), self.vendedor, "No va")
        with self.assertRaises(TransicionInvalida):
            self.emitir(cancelada)

    def test_el_mismo_envio_no_acredita_dos_veces(self):
        venta = self.pedido()
        p = venta.partidas.get()
        clave = uuid.uuid4()
        primera = self.emitir(venta, {p.pk: D("1")}, clave=clave)
        otra = self.emitir(venta, {p.pk: "1.0000"}, clave=clave)
        self.assertEqual((otra.pk, primera.repetida, otra.repetida), (primera.pk, False, True))
        venta.refresh_from_db()
        self.assertEqual(venta.acreditado, primera.total)
        with self.assertRaisesMessage(ValidationError, "ya se usó"):
            self.emitir(venta, {p.pk: D("2")}, clave=clave)


class SaldoTests(NotasBase):
    def test_python_y_la_base_dan_lo_mismo(self):
        venta = self.pedido([partida(self.libro, "4")])
        self.emitir(venta)
        venta.refresh_from_db()
        fila = saldos.anotados(saldos.fuente_de(venta), timezone.localdate()).get(pk=venta.pk)
        self.assertEqual(saldos.saldo_de(venta), D("150.00"))
        self.assertEqual(D(str(fila.dm_saldo_r)), D("150.00"))
        filas = saldos.Pendientes("cobro", contacto=self.cliente).agrupar()
        self.assertEqual(filas[0]["exigido"], D("150.00"))

    def test_a_una_fecha_anterior_a_la_nota_el_saldo_no_la_ve(self):
        venta = self.pedido([partida(self.libro, "4")])
        ayer = timezone.localdate() - timedelta(days=1)
        type(venta).objects.filter(pk=venta.pk).update(aceptada_el=timezone.now() - timedelta(days=5))
        venta.refresh_from_db()
        self.emitir(venta)
        venta.refresh_from_db()
        self.assertEqual(saldos.saldo_de(venta, ayer), D("200.00"))
        self.assertEqual(saldos.saldo_de(venta), D("150.00"))
        fila = saldos.anotados(saldos.fuente_de(venta), ayer).get(pk=venta.pk)
        self.assertEqual(D(str(fila.dm_saldo_r)), D("200.00"))
        self.assertEqual(saldos.saldo_al(self.cliente, "cobro", "MXN", ayer), D("200.00"))

    def test_una_venta_sin_notas_sigue_igual(self):
        venta = self.pedido([partida(self.libro, "4")])
        self.assertEqual(saldos.saldo_de(venta), D("200.00"))
        fila = saldos.anotados(saldos.fuente_de(venta), timezone.localdate()).get(pk=venta.pk)
        self.assertEqual(D(str(fila.dm_cobrable)), D("200.00"))

    def test_estado_de_cuenta_trae_la_nota_y_cuadra(self):
        venta = self.pagada()
        nota = self.emitir(venta)
        hoy = timezone.localdate()
        cuenta = saldos.estado_de_cuenta(self.cliente, SimpleNamespace(desde=date(2020, 1, 1), hasta=hoy))
        conceptos = [(m.concepto, m.cargo, m.abono) for m in cuenta.movimientos if not m.pago]
        self.assertIn((f"Nota de crédito {nota.folio}", D("0"), D("50.00")), conceptos)
        self.assertEqual(cuenta.saldo_final, D("-50.00"))
        self.assertEqual(saldos.saldo_al(self.cliente, "cobro", "MXN", hoy), D("-50.00"))

    def test_en_cobranza_ya_no_se_puede_cobrar_lo_acreditado(self):
        venta = self.pedido([partida(self.libro, "4")])
        self.emitir(venta)
        with self.assertRaises(ValidationError):
            pagos.registrar_cobro(self.cliente, D("200"), documentos=[(venta, D("200"))], forma_pago="01")

    def test_devolucion_de_pagos_llega_hasta_lo_pagado_de_mas(self):
        venta = self.pagada()
        with self.assertRaises(ValidationError):
            pagos.registrar_devolucion(self.cliente, D("50"), documento=venta, forma_pago="01")
        self.emitir(venta)
        venta.refresh_from_db()
        filas = pagos.registrar_devolucion(self.cliente, D("50"), documento=venta, forma_pago="01")
        self.assertEqual((filas[0].tipo, filas[0].monto), (Tipo.DEVOLUCION, D("-50.00")))
        self.assertEqual(saldos.saldo_de(venta), D("0"))


class EntregasTests(NotasBase):
    def test_lo_acreditado_sin_entregar_ya_no_se_entrega(self):
        venta = self.pedido([partida(self.libro, "10")])
        p = venta.partidas.get()
        servicios.registrar_entrega(venta, self.vendedor, {p.pk: D("5")})
        nota = self.emitir(venta, {p.pk: D("7")}, regresan={p.pk: D("5")})
        self.assertEqual(nota.partidas.get().regresa, D("5"))
        venta.refresh_from_db()
        self.assertEqual(servicios.pendientes(venta), {p.pk: D("3")})
        self.assertEqual(venta.estado, Estado.ENTREGA_PARCIAL)
        with self.assertRaises(ValidationError):
            servicios.registrar_entrega(venta, self.vendedor, {p.pk: D("4")})
        servicios.registrar_entrega(venta, self.vendedor, {p.pk: D("3")})
        venta.refresh_from_db()
        self.assertEqual(venta.estado, Estado.ENTREGADA)

    def entregadas_3_de_5(self):
        venta = self.pedido([partida(self.libro, "5")])
        p = venta.partidas.get()
        servicios.registrar_entrega(venta, self.vendedor, {p.pk: D("3")})
        venta.refresh_from_db()
        return venta, p

    def test_por_defecto_regresa_solo_lo_que_pasa_de_lo_no_entregado(self):
        for acreditado, regresa, faltan, estado in (
            ("1", "0", "1", Estado.ENTREGA_PARCIAL),
            ("2", "0", None, Estado.ENTREGADA),
            ("3", "1", None, Estado.ENTREGADA),
            ("5", "3", None, Estado.ENTREGADA),
        ):
            with self.subTest(acreditado=acreditado):
                venta, p = self.entregadas_3_de_5()
                nota = self.emitir(venta, {p.pk: D(acreditado)})
                self.assertEqual(nota.partidas.get().regresa, D(regresa))
                venta.refresh_from_db()
                self.assertEqual(servicios.pendientes(venta), {p.pk: D(faltan)} if faltan else {})
                self.assertEqual(venta.estado, estado)

    def test_por_defecto_cuenta_las_notas_previas(self):
        venta, p = self.entregadas_3_de_5()
        self.assertEqual(self.emitir(venta, {p.pk: D("1")}).partidas.get().regresa, D("0"))
        self.assertEqual(self.emitir(venta, {p.pk: D("2")}).partidas.get().regresa, D("1"))
        self.assertEqual(self.emitir(venta, {p.pk: D("2")}).partidas.get().regresa, D("2"))
        self.assertEqual(servicios.pendientes(venta), {})

    def test_regresan_explicito_se_respeta(self):
        venta, p = self.entregadas_3_de_5()
        nota = self.emitir(venta, {p.pk: D("2")}, regresan={p.pk: D("2")})
        self.assertEqual(nota.partidas.get().regresa, D("2"))
        self.assertEqual(servicios.pendientes(venta), {p.pk: D("2")})
        self.assertEqual(self.emitir(venta, {p.pk: D("1")}).partidas.get().regresa, D("0"))

    def test_lo_que_no_regresa_no_vuelve_a_faltar(self):
        venta = self.pedido([partida(self.libro, "10")])
        p = venta.partidas.get()
        servicios.registrar_entrega(venta, self.vendedor, {p.pk: D("10")})
        venta.refresh_from_db()
        self.emitir(venta, {p.pk: D("2")}, regresan={p.pk: D("0")})
        venta.refresh_from_db()
        self.assertEqual((servicios.pendientes(venta), venta.estado), ({}, Estado.ENTREGADA))

    def test_no_regresa_mas_de_lo_entregado(self):
        venta = self.pedido([partida(self.libro, "10")])
        p = venta.partidas.get()
        servicios.registrar_entrega(venta, self.vendedor, {p.pk: D("1")})
        with self.assertRaises(ValidationError) as caso:
            self.emitir(venta, {p.pk: D("5")}, regresan={p.pk: D("2")})
        self.assertIn(f"regresa_{p.pk}", caso.exception.message_dict)

    def test_con_notas_no_se_cancela_ni_se_revierte_la_entrega(self):
        venta = self.pedido([partida(self.libro, "4")])
        p = venta.partidas.get()
        entrega = servicios.registrar_entrega(venta, self.vendedor, {p.pk: D("4")})
        nota = self.emitir(venta, {p.pk: D("1")})
        with self.assertRaisesMessage(TransicionInvalida, "notas de crédito"):
            servicios.revertir_entrega(entrega, self.vendedor, "Error")
        with self.assertRaisesMessage(TransicionInvalida, "notas de crédito"):
            servicios.cancelar(venta, self.vendedor, "Error")
        notas.cancelar(nota, self.gerente, "Se capturó mal")
        servicios.revertir_entrega(entrega, self.vendedor, "Error")
        servicios.cancelar(venta, self.vendedor, "Error")

    def test_cancelar_regresa_el_saldo_y_la_cuenta_sigue_cerrando(self):
        venta = self.pedido([partida(self.libro, "3", D("33.33"))])
        p = venta.partidas.get()
        primera = self.emitir(venta, {p.pk: D("1")})
        segunda = self.emitir(venta, {p.pk: D("1")})
        notas.cancelar(primera, self.gerente, "Se capturó mal")
        primera.refresh_from_db()
        venta.refresh_from_db()
        self.assertEqual((primera.estado, venta.acreditado), (EstadoNota.CANCELADA, segunda.total))
        with self.assertRaisesMessage(TransicionInvalida, "ya estaba cancelada"):
            notas.cancelar(primera, self.gerente, "Otra vez")
        self.assertEqual(self.emitir(venta, {p.pk: D("2")}).total, D("99.99") - segunda.total)
        venta.refresh_from_db()
        self.assertEqual(venta.acreditado, venta.total)


class FiscalTests(NotasBase):
    def test_entra_por_timbrar_y_sale_con_su_referencia(self):
        nota = self.emitir(self.pedido(), factura_origen="F-12")
        self.assertEqual(list(notas.por_timbrar()), [nota])
        self.assertEqual(nota.factura_origen, "F-12")
        notas.marcar_timbrada(nota, self.gerente, "uuid-egreso")
        nota.refresh_from_db()
        self.assertEqual((nota.estado_fiscal, nota.referencia_fiscal), (EstadoFiscalNota.TIMBRADA, "uuid-egreso"))
        self.assertEqual(list(notas.por_timbrar()), [])
        with self.assertRaisesMessage(TransicionInvalida, "ya está timbrada"):
            notas.marcar_timbrada(nota, self.gerente, "otro")
        with self.assertRaisesMessage(TransicionInvalida, "ya está timbrada"):
            notas.cancelar(nota, self.gerente, "No")

    def test_una_cancelada_no_se_timbra(self):
        nota = self.emitir(self.pedido())
        notas.cancelar(nota, self.gerente, "No")
        self.assertEqual(list(notas.por_timbrar()), [])
        with self.assertRaisesMessage(TransicionInvalida, "cancelada"):
            notas.marcar_timbrada(nota, self.gerente, "x")

    def test_una_nota_de_otro_modulo_no_se_cancela_aqui(self):
        nota = self.emitir(self.pedido(), origen="pos")
        with self.assertRaisesMessage(TransicionInvalida, "es de pos"):
            notas.cancelar(nota, self.gerente, "No")


class OrganizacionTests(DosOrganizaciones):
    def test_hereda_la_organizacion_de_la_venta_y_su_prefijo(self):
        self.a.prefijo_folios = "AAA"
        self.a.save()
        with contexto.usar(organizacion=self.a.pk):
            venta = servicios.guardar_borrador(None, self.jefa, {"cliente": self.cliente}, [partida(self.libro, "2")])
            venta = servicios.aceptar(venta, self.jefa)
        p = venta.partidas.get()
        with contexto.usar(organizacion=self.b.pk):
            nota = notas.emitir(venta, self.jefa, {p.pk: D("1")}, "Regresa")
        self.assertEqual(nota.organizacion, self.a)
        self.assertTrue(nota.folio.startswith("AAA-NC-"))
        with contexto.usar(organizacion=self.a.pk):
            self.assertEqual(list(notas.notas_de(self.jefa)), [nota])
        with contexto.usar(organizacion=self.b.pk):
            self.assertEqual(list(notas.notas_de(self.jefa)), [])
        self.assertEqual(acciones.ejecutar("ventas.nota", self.uno, {"id": nota.pk}).valor["folio"], nota.folio)
        with self.assertRaises(acciones.NoEncontrado):
            acciones.ejecutar("ventas.nota", self.dos, {"id": nota.pk})


class EstadoDeCuentaTests(DosOrganizaciones):
    def test_saldo_final_cuadra_con_ventas_y_notas_en_dos_organizaciones(self):
        hoy = timezone.localdate()
        periodo = SimpleNamespace(desde=hoy, hasta=hoy)
        en_a = self.pedido_en(self.a, "2")  # $100
        en_b = self.pedido_en(self.b, "3")  # $150
        notas.emitir(en_a, self.jefa, {en_a.partidas.get().pk: D("1")}, "Regresa")  # -$50
        notas.emitir(en_b, self.jefa, {en_b.partidas.get().pk: D("1")}, "Regresa")  # -$50
        for organizacion, saldo, n_notas in ((self.a.pk, "50", 1), (self.b.pk, "100", 1), (None, "150", 2)):
            with self.subTest(organizacion=organizacion), contexto.usar(organizacion=organizacion):
                estado = saldos.estado_de_cuenta(self.cliente, periodo)
                self.assertEqual(estado.saldo_final, D(saldo))
                self.assertEqual(estado.saldo_final, saldos.saldo_al(self.cliente, "cobro", "MXN", hoy))
                de_notas = [m for m in estado.movimientos if m.concepto.startswith("Nota de crédito")]
                self.assertEqual(len(de_notas), n_notas)


class ParidadTests(SimpleTestCase):
    def test_todo_servicio_tiene_accion_o_motivo(self):
        self.assertEqual(paridad.huecos(notas, acciones_notas.SIN_ACCION), [])

    def test_las_vistas_no_escriben_notas(self):
        for modulo in (vistas, vistas_captura, vistas_pos):
            with self.subTest(modulo.__name__):
                self.assertEqual(paridad.escrituras_directas(Path(modulo.__file__), notas), [])


@override_settings(DJANGOM=AJUSTES_PAGOS)
class AccionesTests(NotasBase):
    def correr(self, nombre, datos, usuario=None):
        return acciones.ejecutar(nombre, usuario or self.gerente, datos, via="mcp")

    def bitacora(self, hecho, evento):
        ejecucion = Ejecucion.objects.get(pk=hecho.ejecucion)
        self.assertEqual((ejecucion.via, ejecucion.resultado), ("mcp", Resultado.OK))
        self.assertEqual(Evento.objects.get(ejecucion=ejecucion).nombre, evento)

    def entrada(self, venta, cantidad="1", **extra):
        p = venta.partidas.first()
        return {
            "id": venta.pk, "partidas": [{"partida": p.pk, "cantidad": cantidad}], "motivo": "Regresa",
            "clave": str(uuid.uuid4()), **extra,
        }  # fmt: skip

    def test_la_linea_sin_regresa_toma_el_defecto_aunque_otra_lo_traiga(self):
        venta = self.pedido([partida(self.libro, "5"), partida(self.tornillo, "1")])
        libros, tornillos = venta.partidas.order_by("pk")
        servicios.registrar_entrega(venta, self.vendedor, {libros.pk: D("3"), tornillos.pk: D("1")})
        datos = {"id": venta.pk, "motivo": "Regresa", "clave": str(uuid.uuid4()), "partidas": [
            {"partida": libros.pk, "cantidad": "2"}, {"partida": tornillos.pk, "cantidad": "1", "regresa": "0"},
        ]}  # fmt: skip
        hecho = self.correr("ventas.emitir_nota", datos)
        regresa = {ln["partida"]: D(ln["regresa"]) for ln in hecho.valor["partidas"]}
        self.assertEqual(regresa, {libros.pk: D("0"), tornillos.pk: D("0")})

    def test_emitir_deja_evento_y_el_reenvio_no(self):
        venta = self.pedido([partida(self.tornillo, "2")])
        datos = self.entrada(venta)
        hecho = self.correr("ventas.emitir_nota", datos)
        self.bitacora(hecho, "ventas.nota_emitida")
        self.assertEqual(hecho.valor["total"], "116.00")
        self.assertEqual(hecho.valor["partidas"][0]["impuestos"][0]["importe"], "16.00")
        otra = self.correr("ventas.emitir_nota", datos)
        self.assertEqual(otra.valor["id"], hecho.valor["id"])
        self.assertEqual(NotaCredito.objects.count(), 1)
        self.assertFalse(Evento.objects.filter(ejecucion_id=otra.ejecucion).exists())

    def test_permisos(self):
        venta = self.pedido()
        for nombre, datos in (
            ("ventas.emitir_nota", self.entrada(venta)),
            ("ventas.cancelar_nota", {"id": 1, "motivo": "x"}),
            ("ventas.marcar_nota_timbrada", {"id": 1, "referencia": "x"}),
        ):
            with self.subTest(nombre), self.assertRaises(acciones.SinPermiso):
                self.correr(nombre, datos, self.vendedor)

    def test_regla_de_negocio_sale_rechazada_por_campo(self):
        venta = self.pedido()
        with self.assertRaises(acciones.ReglaDeNegocio):
            self.correr("ventas.emitir_nota", self.entrada(venta, "99"))
        self.assertFalse(NotaCredito.objects.exists())

    def test_una_partida_repetida_no_se_cuela(self):
        venta = self.pedido()
        datos = self.entrada(venta)
        datos["partidas"] *= 2
        with self.assertRaises(acciones.ReglaDeNegocio):
            self.correr("ventas.emitir_nota", datos)

    def test_almacen_que_no_existe(self):
        with override_settings(DJANGOM={**AJUSTES_PAGOS, "VENTAS_INVENTARIO": False}):
            venta = self.pedido()
            with self.assertRaises(acciones.ReglaDeNegocio):
                self.correr("ventas.emitir_nota", self.entrada(venta, almacen=999))

    def test_calcular_no_guarda_y_dice_lo_mismo_que_emitir(self):
        venta = self.pedido([partida(self.tornillo, "2")])
        p = venta.partidas.get()
        hecho = self.correr(
            "ventas.calcular_nota", {"id": venta.pk, "partidas": [{"partida": p.pk, "cantidad": "1"}]}, self.consulta
        )
        self.assertEqual((hecho.valor["total"], hecho.valor["disponible"][str(p.pk)]), ("116.00", D("2.0000")))
        self.assertFalse(NotaCredito.objects.exists())

    def test_cancelar_y_marcar(self):
        nota = self.emitir(self.pedido())
        hecho = self.correr("ventas.marcar_nota_timbrada", {"id": nota.pk, "referencia": "uuid"})
        self.bitacora(hecho, "ventas.nota_timbrada")
        otra = self.emitir(self.pedido())
        hecho = self.correr("ventas.cancelar_nota", {"id": otra.pk, "motivo": "Mal"})
        self.bitacora(hecho, "ventas.nota_cancelada")
        self.assertEqual(hecho.valor["estado"], "cancelada")

    def test_lista_por_estado_fiscal_y_periodo(self):
        hoy = timezone.localdate()
        nota = self.emitir(self.pedido())
        timbrada = self.emitir(self.pedido())
        notas.marcar_timbrada(timbrada, self.gerente, "u")
        hecho = self.correr("ventas.notas", {"estado_fiscal": "por_timbrar"}, self.consulta)
        self.assertEqual([n["id"] for n in hecho.valor["notas"]], [nota.pk])
        hecho = self.correr("ventas.notas", {"mes": f"{hoy:%Y-%m}"}, self.consulta)
        self.assertEqual(hecho.valor["total"], 2)
        hecho = self.correr("ventas.notas", {"mes": "2021-01"}, self.consulta)
        self.assertEqual(hecho.valor["total"], 0)

    def test_lo_ajeno_no_se_encuentra_con_alcance_por_vendedor(self):
        nota = self.emitir(self.pedido(usuario=self.vendedor))
        ajustes = {**AJUSTES_PAGOS, "VENTAS_ALCANCE_POR_VENDEDOR": True}
        with override_settings(DJANGOM=ajustes):
            self.assertEqual(list(notas.notas_de(self.vendedor)), [nota])
            self.assertEqual(list(notas.notas_de(self.otro)), [])
            with self.assertRaises(acciones.NoEncontrado):
                self.correr("ventas.nota", {"id": nota.pk}, self.otro)

    def test_detalle_de_la_venta_dice_lo_acreditado_y_lo_pendiente(self):
        venta = self.pedido([partida(self.libro, "4")])
        self.emitir(venta)
        hecho = self.correr("ventas.detalle", {"id": venta.pk}, self.consulta)
        self.assertEqual((hecho.valor["acreditado"], len(hecho.valor["notas_credito"])), (D("50.00"), 1))
        self.assertEqual(hecho.valor["partidas"][0]["pendiente"], D("3"))
        self.assertTrue(permisos.puede(self.gerente, "ventas.administrar"))


class ProductoArchivadoTests(NotasBase):
    def test_se_acredita_aunque_el_catalogo_haya_cambiado(self):
        venta = self.pedido([partida(self.libro, "2")])
        Producto.objects.filter(pk=self.libro.pk).update(activo=False, precio=D("999"))
        nota = self.emitir(venta)
        self.assertEqual(nota.total, Decimal("50.00"))
