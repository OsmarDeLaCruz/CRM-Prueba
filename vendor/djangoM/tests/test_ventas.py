"""Servicios de djangom.ventas: totales por djangom.impuestos, copia del producto, transiciones, entregas,
cancelación, folios y copia de una venta.

Hallazgos de origen (Creativo): H151 (precio a 4 decimales), H18 (sin precio no se guarda en cero), H149 (tope del
total), N06 (fecha fuera de rango), N47 (tope de partidas), H26 (acción sobre un estado viejo), H84 (repetir con el
precio de hoy), token_alta (doble clic, auditoría 2026-10-09).
"""

from datetime import timedelta
from unittest import mock

from django.core.exceptions import ValidationError
from django.test import override_settings
from django.utils import timezone

from djangom.auditoria import Evento, historial
from djangom.catalogo.models import ListaPrecios, PrecioEnLista
from djangom.folios.models import Serie
from djangom.ventas import inventario, servicios
from djangom.ventas.models import Estado, EstadoEntrega, PartidaVenta, Venta
from djangom.ventas.servicios import TransicionInvalida

from .ventas_base import AJUSTES, Base, D, ocultar_primera, partida, producto


class TotalesTest(Base):
    """Casos dorados: los montos salen de djangom.impuestos y quedan materializados en la venta y en cada partida."""

    def test_iva_mixto_16_0_y_exento(self):
        v = self.venta([
            partida(self.tornillo, "2"), partida(self.libro, "1"), partida(self.consulta_medica, "3"),
        ])  # fmt: skip
        self.assertEqual((v.subtotal, v.descuento, v.traslados, v.retenciones, v.total),
                         (D("340.00"), D("0.00"), D("32.00"), D("0.00"), D("372.00")))  # fmt: skip
        importes = list(v.partidas.values_list("importe", "traslados", "total"))
        self.assertEqual(importes, [(D("200.00"), D("32.00"), D("232.00")), (D("50.00"), D("0.00"), D("50.00")),
                                    (D("90.00"), D("0.00"), D("90.00"))])  # fmt: skip

    def test_descuento_por_partida(self):
        v = self.venta([partida(self.tornillo, "10", descuento_porcentaje=D("10"))])
        self.assertEqual(
            (v.subtotal, v.descuento, v.traslados, v.total), (D("1000.00"), D("100.00"), D("144.00"), D("1044.00"))
        )

    def test_retenciones_de_iva_e_isr(self):
        v = self.venta([partida(self.asesoria)])
        self.assertEqual((v.subtotal, v.traslados, v.retenciones, v.total),
                         (D("10000.00"), D("1600.00"), D("2066.67"), D("9533.33")))  # fmt: skip

    def test_precio_con_cuatro_decimales(self):
        # H151: el precio por pieza de un millar no cabe en centavos.
        v = self.venta([partida(self.tornillo, "1000", "0.9358")])
        p = v.partidas.get()
        self.assertEqual(
            (p.precio_unitario, p.importe, v.traslados, v.total), (D("0.9358"), D("935.80"), D("149.73"), D("1085.53"))
        )
        self.assertEqual(p.origen_precio, "manual")

    def test_el_total_es_el_del_documento_de_impuestos(self):
        v = self.venta([partida(self.tornillo, "3", "33.3333"), partida(self.asesoria, "1", "1234.56")])
        doc = servicios.calculo(v.partidas.all(), "MXN")
        self.assertEqual((v.subtotal, v.traslados, v.retenciones, v.total),
                         (doc.subtotal, doc.total_traslados, doc.total_retenciones, doc.total))  # fmt: skip

    def test_sin_partidas_todo_en_cero(self):
        v = self.venta([])
        self.assertEqual((v.subtotal, v.total), (D("0"), D("0")))

    def test_el_total_que_no_cabe_no_se_guarda(self):
        # H149: el subtotal en el tope dejaba de caber al sumarle el IVA.
        with self.assertRaisesMessage(ValidationError, "máximo"):
            self.venta([partida(self.tornillo, "9999999999", "999")])
        self.assertFalse(Venta.objects.exists())


class PrecioSugeridoTest(Base):
    def test_sin_precio_toma_el_de_la_lista_por_cantidad(self):
        mayoreo = ListaPrecios.objects.create(nombre="Mayoreo")
        PrecioEnLista.objects.create(lista=mayoreo, producto=self.tornillo, cantidad_minima=D("10"), precio=D("80"))
        v = self.venta([partida(self.tornillo, "12"), partida(self.tornillo, "2")], lista=mayoreo)
        precios = list(v.partidas.values_list("precio_unitario", "origen_precio"))
        self.assertEqual(precios, [(D("80.0000"), "fijo"), (D("100.0000"), "base")])

    def test_el_capturado_igual_al_de_catalogo_conserva_su_origen(self):
        v = self.venta([partida(self.tornillo, "1", "100")])
        self.assertEqual(v.partidas.get().origen_precio, "base")

    def test_producto_sin_precio_no_queda_en_cero(self):
        # H18.
        sello = producto("SE-1", "0", nombre="Sello")
        for precio in (None, "0"):
            with self.subTest(precio=precio), self.assertRaises(ValidationError) as error:
                self.venta([partida(sello, "1", precio)])
            self.assertIn("Sin precio de catálogo", error.exception.message_dict["partidas-0-precio_unitario"][0])

    def test_la_partida_libre_puede_ir_en_cero_pero_no_sin_precio(self):
        v = self.venta([partida(None, "1", "0", descripcion="Cortesía")])
        self.assertEqual(v.total, D("0"))
        with self.assertRaises(ValidationError) as error:
            self.venta([partida(None, "1", descripcion="Flete")])
        self.assertIn("partidas-0-precio_unitario", error.exception.message_dict)

    def test_otra_moneda_pide_el_precio(self):
        dolar = producto("U-1", "10", moneda="USD")
        with self.assertRaises(ValidationError) as error:
            self.venta([partida(dolar)])
        self.assertIn("en USD", error.exception.message_dict["partidas-0-precio_unitario"][0])

    def test_errores_de_varias_partidas_juntos_y_por_campo(self):
        with self.assertRaises(ValidationError) as error:
            self.venta([partida(self.tornillo, "0"), partida(None, "1", "5"), partida(self.tornillo, "1.23456")])
        llaves = set(error.exception.message_dict)
        self.assertEqual(llaves, {"partidas-0-cantidad", "partidas-1-descripcion", "partidas-2-cantidad"})

    def test_tope_de_partidas(self):
        # N47.
        with override_settings(DJANGOM={**AJUSTES, "VENTAS_MAX_PARTIDAS": 2}):
            with self.assertRaisesMessage(ValidationError, "hasta 2 partidas"):
                self.venta([partida(self.tornillo)] * 3)


class CopiaDelProductoTest(Base):
    def test_la_partida_no_cambia_si_cambia_el_producto(self):
        v = self.venta()
        self.tornillo.codigo, self.tornillo.precio, self.tornillo.costo, self.tornillo.iva = (
            "T-9",
            D("500"),
            D("1"),
            "0",
        )
        self.tornillo.unidad_texto = "caja"
        self.tornillo.save()
        p = v.partidas.get()
        self.assertEqual((p.codigo, p.precio_unitario, p.costo_unitario, p.fiscal["iva"], p.unidad_texto),
                         ("T-1", D("100.0000"), D("60.0000"), "16", "pieza"))  # fmt: skip
        servicios.recalcular(v)
        v.refresh_from_db()
        self.assertEqual(v.total, D("232.00"))

    def test_editar_el_borrador_conserva_la_copia_de_lo_que_no_cambio(self):
        v = self.venta()
        p = v.partidas.get()
        self.tornillo.iva = "0"
        self.tornillo.save()
        servicios.guardar_borrador(v, self.vendedor, {}, [partida(self.tornillo, "3", "100", id=p.pk)])
        p.refresh_from_db()
        self.assertEqual((p.cantidad, p.fiscal["iva"]), (D("3"), "16"))

    def test_cambiar_de_producto_toma_la_copia_del_nuevo(self):
        v = self.venta()
        p = v.partidas.get()
        servicios.guardar_borrador(v, self.vendedor, {}, [partida(self.libro, "1", id=p.pk)])
        p.refresh_from_db()
        self.assertEqual((p.codigo, p.fiscal["iva"], p.descripcion), ("L-1", "0", "Libro"))

    def test_la_partida_libre_lleva_la_configuracion_fiscal_del_ajuste(self):
        v = self.venta([partida(None, "1", "100", descripcion="Flete")])
        p = v.partidas.get()
        self.assertEqual((p.fiscal["iva"], p.clave_prod_serv, p.inventariable), ("16", "01010101", False))
        self.assertEqual(v.total, D("116.00"))


class BorradorTest(Base):
    def test_alta_con_folio_vigencia_y_bitacora(self):
        v = self.venta()
        self.assertEqual(
            (v.folio, v.estado, v.vendedor, v.creado_por), ("COT-00001", Estado.BORRADOR, self.vendedor, self.vendedor)
        )
        self.assertEqual(v.vigencia, v.fecha + timedelta(days=15))
        self.assertEqual((v.metodo_pago, v.uso_cfdi), ("PUE", "G03"))
        self.assertEqual(historial(v).get().evento, Evento.CREADO)

    def test_credito_lleva_ppd_y_forma_99(self):
        v = self.venta(condicion="credito", dias_credito=30)
        self.assertEqual((v.metodo_pago, v.forma_pago), ("PPD", "99"))
        with self.assertRaises(ValidationError) as error:
            self.venta(condicion="credito", dias_credito=30, forma_pago="03")
        self.assertIn("forma_pago", error.exception.message_dict)
        with self.assertRaises(ValidationError) as error:
            self.venta(condicion="credito")
        self.assertIn("dias_credito", error.exception.message_dict)

    def test_reenvio_del_mismo_formulario_no_duplica(self):
        token = "6f1c2c1e-6f0a-4b8e-9a43-0d6c1e2b3a4f"
        a = servicios.guardar_borrador(
            None, self.vendedor, {"cliente": self.cliente}, [partida(self.tornillo)], token=token
        )
        b = servicios.guardar_borrador(
            None, self.vendedor, {"cliente": self.cliente}, [partida(self.tornillo)], token=token
        )
        self.assertEqual((a.pk, Venta.objects.count()), (b.pk, 1))

    def test_doble_envio_simultaneo_devuelve_la_venta_creada(self):
        """Consejo 2026-10-16: los dos envíos ven a la vez que el token no existe; el segundo chocaba con la clave
        única (IntegrityError, 500). Se simula ocultándole al segundo la venta del primero en la revisión previa."""
        token = "6f1c2c1e-6f0a-4b8e-9a43-0d6c1e2b3a4f"
        a = servicios.guardar_borrador(None, self.vendedor, {"cliente": self.cliente}, [partida(self.tornillo)],
                                       token=token)  # fmt: skip
        with ocultar_primera(Venta):
            b = servicios.guardar_borrador(None, self.vendedor, {"cliente": self.cliente}, [partida(self.tornillo)],
                                           token=token)  # fmt: skip
        self.assertEqual((a.pk, Venta.objects.count()), (b.pk, 1))

    def test_fecha_fuera_de_rango_y_vigencia_antes_de_la_fecha(self):
        # N06.
        with self.assertRaises(ValidationError) as error:
            self.venta(fecha=timezone.localdate() + timedelta(days=90))
        self.assertIn("fecha", error.exception.message_dict)
        with self.assertRaises(ValidationError) as error:
            self.venta(vigencia=timezone.localdate() - timedelta(days=1))
        self.assertIn("vigencia", error.exception.message_dict)

    def test_cliente_archivado_o_solo_proveedor(self):
        from djangom.contactos import servicios as contactos

        proveedor = contactos.crear(
            self.gerente, {"tipo": "persona", "nombre": "Prov", "es_cliente": False, "es_proveedor": True}
        )
        with self.assertRaisesMessage(ValidationError, "no está activo como cliente"):
            self.venta(cliente=proveedor)

    def test_direccion_de_otro_contacto(self):
        from djangom.contactos import servicios as contactos

        otro = contactos.crear(self.gerente, {"tipo": "persona", "nombre": "Otra"})
        with self.assertRaises(ValidationError) as error:
            self.venta(cliente=otro, direccion_entrega=self.direccion)
        self.assertIn("direccion_entrega", error.exception.message_dict)

    def test_moneda_extranjera_pide_tipo_de_cambio(self):
        with self.assertRaises(ValidationError) as error:
            self.venta([partida(None, "1", "10", descripcion="Flete")], moneda="USD")
        self.assertIn("tipo_cambio", error.exception.message_dict)
        v = self.venta([partida(None, "1", "10", descripcion="Flete")], moneda="USD", tipo_cambio=D("18.5"))
        self.assertEqual((v.moneda, v.total), ("USD", D("11.60")))

    def test_agregar_quitar_y_mover_partidas(self):
        v = self.venta([partida(self.tornillo), partida(self.libro)])
        nueva = servicios.agregar_partida(v, self.vendedor, partida(None, "1", "10", descripcion="Flete"))
        self.assertEqual(nueva.orden, 3)
        servicios.mover_partida(nueva, self.vendedor, 1)
        self.assertEqual(list(v.partidas.values_list("descripcion", flat=True)), ["Flete", "Tornillo", "Libro"])
        servicios.quitar_partida(v.partidas.get(descripcion="Tornillo"), self.vendedor)
        v.refresh_from_db()
        self.assertEqual((list(v.partidas.values_list("orden", flat=True)), v.total), ([1, 2], D("61.60")))

    def test_la_edicion_queda_en_la_bitacora(self):
        v = self.venta()
        servicios.guardar_borrador(v, self.vendedor, {"notas": "Entrega en planta"}, [partida(self.tornillo, "5")])
        registro = historial(v).filter(evento=Evento.CAMPO).get()
        self.assertIn("Partidas", registro.cambios)
        self.assertIn("notas", registro.cambios)

    def test_solo_el_borrador_se_edita(self):
        v = servicios.enviar(self.venta(), self.vendedor)
        with self.assertRaisesMessage(TransicionInvalida, "Solo se edita un borrador"):
            servicios.guardar_borrador(v, self.vendedor, {"notas": "x"}, None)


class TransicionesTest(Base):
    def test_ciclo_completo(self):
        v = servicios.enviar(self.venta(direccion_entrega=self.direccion), self.vendedor)
        self.assertEqual(v.estado, Estado.ENVIADA)
        self.assertEqual(v.datos_cliente["rfc"], "EJE010101AB1")
        self.assertIn("Av. Juárez 100", v.entrega_en)
        v = servicios.aceptar(v, self.vendedor)
        self.assertEqual((v.estado, v.folio_pedido, str(v)), (Estado.ACEPTADA, "PED-00001", "PED-00001"))
        p = v.partidas.get()
        servicios.registrar_entrega(v, self.vendedor, {p.pk: D("2")})
        v.refresh_from_db()
        self.assertEqual(v.estado, Estado.ENTREGADA)
        self.assertIsNotNone(v.entregada_el)
        estados = [r.cambios["estado"][1] for r in historial(v).filter(evento=Evento.ESTADO).order_by("pk")]
        self.assertEqual(estados, ["enviada", "aceptada", "entregada"])

    def test_el_congelado_no_sigue_a_la_ficha_del_cliente(self):
        v = servicios.enviar(self.venta(), self.vendedor)
        self.cliente.razon_social = "Otra Razón"
        self.cliente.save()
        v.refresh_from_db()
        self.assertEqual(v.datos_cliente["razon_social"], "")

    def test_borrador_se_acepta_directo_y_enviada_vuelve_a_borrador(self):
        v = servicios.aceptar(self.venta(), self.vendedor)
        self.assertEqual(v.estado, Estado.ACEPTADA)
        w = servicios.reabrir(servicios.enviar(self.venta(), self.vendedor), self.vendedor)
        self.assertEqual(w.estado, Estado.BORRADOR)

    def test_transiciones_invalidas_dicen_por_que(self):
        pedido = self.pedido()
        casos = [
            (servicios.enviar, pedido, "No se puede enviar: está pedido."),
            (servicios.aceptar, pedido, "No se puede aceptar como pedido: está pedido."),
            (servicios.reabrir, pedido, "Solo una cotización enviada vuelve a borrador"),
        ]
        for funcion, venta, mensaje in casos:
            with self.subTest(funcion=funcion.__name__), self.assertRaisesMessage(TransicionInvalida, mensaje):
                funcion(venta, self.vendedor)
        borrador = self.venta()
        with self.assertRaisesMessage(TransicionInvalida, "Solo un pedido por entregar"):
            servicios.registrar_entrega(borrador, self.vendedor, {borrador.partidas.get().pk: 1})

    def test_sin_partidas_no_se_envia_ni_se_acepta(self):
        v = self.venta([])
        for funcion in (servicios.enviar, servicios.aceptar):
            with (
                self.subTest(funcion=funcion.__name__),
                self.assertRaisesMessage(TransicionInvalida, "al menos una partida"),
            ):
                funcion(v, self.vendedor)

    def test_la_accion_lee_el_estado_de_la_base_y_no_el_de_la_pagina(self):
        # H26: la página vieja todavía cree que es borrador.
        v = self.venta()
        vieja = Venta.objects.get(pk=v.pk)
        servicios.aceptar(v, self.vendedor)
        with self.assertRaisesMessage(TransicionInvalida, "está pedido"):
            servicios.enviar(vieja, self.vendedor)

    def test_vencida(self):
        v = self.venta()
        Venta.objects.filter(pk=v.pk).update(vigencia=timezone.localdate() - timedelta(days=1))
        v.refresh_from_db()
        self.assertTrue(v.vencida)
        self.assertFalse(servicios.aceptar(v, self.vendedor).vencida)


class EntregasTest(Base):
    def setUp(self):
        self.v = self.pedido([partida(self.tornillo, "10"), partida(self.libro, "4")])
        self.t, self.l = self.v.partidas.all()

    def test_parciales_hasta_completar(self):
        e1 = servicios.registrar_entrega(self.v, self.vendedor, {self.t.pk: D("4"), self.l.pk: ""})
        self.v.refresh_from_db()
        self.assertEqual((e1.numero, self.v.estado), (1, Estado.ENTREGA_PARCIAL))
        self.assertEqual(servicios.pendientes(self.v), {self.t.pk: D("6"), self.l.pk: D("4")})
        servicios.registrar_entrega(self.v, self.vendedor, {self.t.pk: D("6"), self.l.pk: D("4")})
        self.v.refresh_from_db()
        self.assertEqual(self.v.estado, Estado.ENTREGADA)

    def test_no_se_entrega_de_mas(self):
        servicios.registrar_entrega(self.v, self.vendedor, {self.t.pk: D("8")})
        with self.assertRaises(ValidationError) as error:
            servicios.registrar_entrega(self.v, self.vendedor, {self.t.pk: D("3")})
        self.assertIn("solo falta entregar 2", error.exception.message_dict[f"cantidad_{self.t.pk}"][0])
        self.assertEqual(self.v.entregas.count(), 1)

    def test_vacia_negativa_futura(self):
        with self.assertRaisesMessage(ValidationError, "al menos una partida"):
            servicios.registrar_entrega(self.v, self.vendedor, {self.t.pk: "0"})
        with self.assertRaises(ValidationError) as error:
            servicios.registrar_entrega(self.v, self.vendedor, {self.t.pk: D("-1")})
        self.assertIn(f"cantidad_{self.t.pk}", error.exception.message_dict)
        with self.assertRaises(ValidationError) as error:
            servicios.registrar_entrega(
                self.v, self.vendedor, {self.t.pk: D("1")}, fecha=timezone.localdate() + timedelta(days=1)
            )
        self.assertIn("fecha", error.exception.message_dict)

    def test_revertir_regresa_el_estado(self):
        e = servicios.registrar_entrega(self.v, self.vendedor, {self.t.pk: D("10"), self.l.pk: D("4")})
        with self.assertRaises(ValidationError):
            servicios.revertir_entrega(e, self.vendedor, "")
        servicios.revertir_entrega(e, self.vendedor, "Se capturó en el pedido equivocado")
        self.v.refresh_from_db()
        e.refresh_from_db()
        self.assertEqual(
            (self.v.estado, self.v.entregada_el, e.estado), (Estado.ACEPTADA, None, EstadoEntrega.REVERTIDA)
        )
        with self.assertRaisesMessage(TransicionInvalida, "ya estaba revertida"):
            servicios.revertir_entrega(e, self.vendedor, "otra vez")


class CancelarTest(Base):
    def test_sin_entregas_con_motivo(self):
        v = self.pedido()
        with self.assertRaises(ValidationError):
            servicios.cancelar(v, self.vendedor, "  ")
        v = servicios.cancelar(v, self.vendedor, "El cliente ya no lo quiere")
        self.assertEqual((v.estado, v.motivo_cancelacion), (Estado.CANCELADA, "El cliente ya no lo quiere"))
        self.assertEqual(historial(v).filter(evento=Evento.ESTADO).first().nota, "El cliente ya no lo quiere")
        with self.assertRaisesMessage(TransicionInvalida, "Ya estaba cancelada"):
            servicios.cancelar(v, self.vendedor, "otra vez")

    def test_con_entregas_lo_impide_hasta_revertirlas(self):
        v = self.pedido([partida(self.tornillo, "5")])
        e = servicios.registrar_entrega(v, self.vendedor, {v.partidas.get().pk: D("2")})
        with self.assertRaisesMessage(TransicionInvalida, "Tiene 1 entrega registrada: reviértela antes de cancelar."):
            servicios.cancelar(v, self.vendedor, "No pagó")
        servicios.revertir_entrega(e, self.vendedor, "Regresó la mercancía")
        self.assertEqual(servicios.cancelar(v, self.vendedor, "No pagó").estado, Estado.CANCELADA)

    def test_cotizacion_cancelada_no_toma_folio_de_pedido(self):
        v = servicios.cancelar(self.venta(), self.vendedor, "Perdida")
        self.assertEqual(v.folio_pedido, "")


class FoliosTest(Base):
    def test_dos_series_sin_huecos(self):
        a, b = self.venta(), self.venta()
        servicios.aceptar(b, self.vendedor)
        c = servicios.aceptar(self.venta(), self.vendedor)
        b.refresh_from_db()
        self.assertEqual([a.folio, b.folio, c.folio], ["COT-00001", "COT-00002", "COT-00003"])
        self.assertEqual([b.folio_pedido, c.folio_pedido], ["PED-00001", "PED-00002"])

    def test_sin_huecos_ante_un_rollback(self):
        v = self.venta()
        with mock.patch.object(inventario, "sincronizar_reservas", side_effect=ValidationError("Sin existencia")):
            with self.assertRaises(ValidationError):
                servicios.aceptar(v, self.vendedor)
        v.refresh_from_db()
        self.assertEqual((v.estado, v.folio_pedido), (Estado.BORRADOR, ""))
        self.assertEqual(servicios.aceptar(v, self.vendedor).folio_pedido, "PED-00001")

    def test_alta_que_falla_no_gasta_folio(self):
        with mock.patch.object(PartidaVenta.objects, "bulk_create", side_effect=RuntimeError("se cayó la base")):
            with self.assertRaises(RuntimeError):
                self.venta()
        self.assertEqual(self.venta().folio, "COT-00001")

    def test_la_serie_configurada_manda(self):
        Serie.objects.create(clave="cotizaciones", prefijo="Q", relleno=3)
        self.assertEqual(self.venta().folio, "Q001")


class DuplicarTest(Base):
    def test_copia_con_el_precio_de_hoy_y_la_libre_como_estaba(self):
        # H84.
        v = self.pedido(
            [partida(self.tornillo, "2", "90"), partida(None, "1", "15", descripcion="Flete", fiscal={"iva": "0"})]
        )
        self.tornillo.precio = D("110")
        self.tornillo.save()
        copia = servicios.duplicar(v, self.otro)
        self.assertEqual((copia.estado, copia.vendedor, copia.cliente), (Estado.BORRADOR, self.otro, self.cliente))
        self.assertNotEqual(copia.folio, v.folio)
        filas = list(copia.partidas.values_list("descripcion", "precio_unitario", "traslados"))
        self.assertEqual(filas, [("Tornillo", D("110.0000"), D("35.20")), ("Flete", D("15.0000"), D("0.00"))])
        self.assertTrue(historial(copia).filter(evento=Evento.NOTA, nota__startswith="Copia de PED-00001").exists())
