"""djangom.compras: captura de la orden, totales dorados por djangom.impuestos, transiciones, recepciones parciales y en
exceso, entrada a inventario con su costo (y el costo promedio que resulta), reverso y cancelación.

Hallazgos de origen: ninguno (módulo en incubación, docs/dominio.md); sigue las reglas de djangom.ventas.
"""

from unittest import skipUnless

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TransactionTestCase, override_settings
from django.utils import timezone

from djangom.auditoria.models import Registro
from djangom.catalogo.models import Producto
from djangom.compras import servicios
from djangom.compras.models import Estado, EstadoRecepcion, OrdenCompra, PartidaRecepcion
from djangom.contactos.models import Contacto
from djangom.inventario.models import Almacen, Existencia, Movimiento

from .compras_base import AJUSTES, Base, D, partida
from .test_folios import _admite_hilos
from .ventas_base import ocultar_primera


class CapturaTest(Base):
    def test_alta_toma_folio_y_congela_el_producto(self):
        orden = self.orden()
        self.assertTrue(orden.folio.startswith("OC-"))
        self.assertEqual(orden.estado, Estado.BORRADOR)
        self.assertEqual(orden.comprador, self.comprador)
        p = orden.partidas.get()
        self.assertEqual((p.codigo, p.unidad_texto, p.costo_unitario, p.inventariable), ("T-1", "pieza", D("50"), True))
        self.tornillo.costo = D("70")
        self.tornillo.save()
        p.refresh_from_db()
        self.assertEqual(p.costo_unitario, D("50"))
        self.assertTrue(Registro.objects.filter(object_id=str(orden.pk), evento="creado").exists())

    def test_totales_dorados(self):
        casos = [
            ([partida(self.tornillo, "10")], ("500.00", "0.00", "80.00", "0.00", "580.00")),
            ([partida(self.libro, "3")], ("120.00", "0.00", "0.00", "0.00", "120.00")),
            ([partida(self.flete, "1")], ("1000.00", "0.00", "160.00", "40.00", "1120.00")),
            (
                [partida(self.tornillo, "10", descuento_porcentaje=D("10"))],
                ("500.00", "50.00", "72.00", "0.00", "522.00"),
            ),
            ([partida(self.tornillo, "2.5", "12.3456")], ("30.86", "0.00", "4.94", "0.00", "35.80")),
        ]
        for partidas, esperado in casos:
            with self.subTest(esperado=esperado):
                o = self.orden(partidas)
                montos = tuple(
                    f"{getattr(o, c):.2f}" for c in ("subtotal", "descuento", "traslados", "retenciones", "total")
                )
                self.assertEqual(montos, esperado)

    def test_partida_libre_y_errores_por_renglon(self):
        o = self.orden([partida(None, "2", "100", descripcion="Mantenimiento")])
        self.assertEqual(o.total, D("232.00"))
        with self.assertRaises(ValidationError) as error:
            self.orden([partida(self.tornillo, "0"), partida(None, "1", "5")])
        self.assertIn("partidas-0-cantidad", error.exception.message_dict)
        self.assertIn("partidas-1-descripcion", error.exception.message_dict)

    def test_sin_costo_en_dolares_pide_el_costo(self):
        with self.assertRaises(ValidationError) as error:
            self.orden(moneda="USD", tipo_cambio=D("18.5"))
        self.assertIn("partidas-0-costo_unitario", error.exception.message_dict)

    def test_encabezado_valida_proveedor_y_condiciones(self):
        with self.assertRaises(ValidationError) as error:
            self.orden(proveedor=self.cliente)
        self.assertIn("proveedor", error.exception.message_dict)
        with self.assertRaises(ValidationError) as error:
            self.orden(condicion="credito")
        self.assertIn("dias_credito", error.exception.message_dict)
        with self.assertRaises(ValidationError) as error:
            self.orden(moneda="USD")
        self.assertIn("tipo_cambio", error.exception.message_dict)

    def test_token_hace_idempotente_el_alta(self):
        import uuid

        token = uuid.uuid4()
        a = servicios.guardar_borrador(None, self.comprador, {"proveedor": self.proveedor}, [partida(self.tornillo)],
                                       token=token)  # fmt: skip
        b = servicios.guardar_borrador(None, self.comprador, {"proveedor": self.proveedor}, [partida(self.tornillo)],
                                       token=token)  # fmt: skip
        self.assertEqual(a.pk, b.pk)

    def test_doble_envio_simultaneo_devuelve_la_orden_creada(self):
        """Consejo 2026-10-16: la misma carrera que en ventas (ver test_ventas)."""
        import uuid

        token = uuid.uuid4()
        a = servicios.guardar_borrador(None, self.comprador, {"proveedor": self.proveedor}, [partida(self.tornillo)],
                                       token=token)  # fmt: skip
        with ocultar_primera(OrdenCompra):
            b = servicios.guardar_borrador(None, self.comprador, {"proveedor": self.proveedor},
                                           [partida(self.tornillo)], token=token)  # fmt: skip
        self.assertEqual((a.pk, OrdenCompra.objects.count()), (b.pk, 1))

    def test_editar_borrador_reemplaza_partidas(self):
        o = self.orden()
        actual = o.partidas.get()
        servicios.guardar_borrador(
            o, self.comprador, {}, [partida(self.tornillo, "4", id=actual.pk), partida(self.libro)]
        )
        o.refresh_from_db()
        self.assertEqual(o.partidas.count(), 2)
        self.assertEqual(o.total, D("272.00"))


class TransicionesTest(Base):
    def test_enviar_congela_y_ya_no_se_edita(self):
        o = self.enviada()
        self.assertEqual(o.estado, Estado.ENVIADA)
        self.assertEqual(o.datos_proveedor["rfc"], self.proveedor.rfc)
        with self.assertRaises(servicios.TransicionInvalida):
            servicios.guardar_borrador(o, self.comprador, {}, None)
        with self.assertRaises(servicios.TransicionInvalida):
            servicios.enviar(o, self.comprador)

    def test_sin_partidas_no_se_envia(self):
        o = self.orden([])
        with self.assertRaises(servicios.TransicionInvalida):
            servicios.enviar(o, self.comprador)

    def test_reabrir_solo_sin_recepciones(self):
        o = servicios.reabrir(self.enviada(), self.comprador)
        self.assertEqual(o.estado, Estado.BORRADOR)
        o = self.recibida("2")
        with self.assertRaises(servicios.TransicionInvalida):
            servicios.reabrir(o, self.comprador)

    def test_borrador_no_recibe(self):
        o = self.orden()
        with self.assertRaises(servicios.TransicionInvalida):
            servicios.recibir(o, self.comprador, {o.partidas.get().pk: 1})

    def test_cancelar_pide_motivo_y_no_con_recepciones_vigentes(self):
        o = self.recibida("3")
        with self.assertRaises(ValidationError):
            servicios.cancelar(o, self.comprador, "")
        with self.assertRaises(servicios.TransicionInvalida):
            servicios.cancelar(o, self.comprador, "Ya no se necesita")
        servicios.revertir_recepcion(o.recepciones.get(), self.comprador, "Llegó mal")
        o = servicios.cancelar(o, self.comprador, "Ya no se necesita")
        self.assertEqual((o.estado, o.motivo_cancelacion), (Estado.CANCELADA, "Ya no se necesita"))
        with self.assertRaises(servicios.TransicionInvalida):
            servicios.cancelar(o, self.comprador, "otra vez")

    def test_recibida_no_se_cancela(self):
        o = self.recibida("10")
        self.assertEqual(o.estado, Estado.RECIBIDA)
        servicios.revertir_recepcion(o.recepciones.get(), self.comprador, "error")
        o.refresh_from_db()
        self.assertEqual(o.estado, Estado.ENVIADA)


class RecepcionesTest(Base):
    def test_parciales_hasta_completar(self):
        o = self.enviada([partida(self.tornillo, "10"), partida(self.libro, "3")])
        tornillo, libro = o.partidas.all()
        servicios.recibir(o, self.comprador, {tornillo.pk: D("4")})
        o.refresh_from_db()
        self.assertEqual(o.estado, Estado.RECIBIDA_PARCIAL)
        self.assertEqual(servicios.pendientes(o), {tornillo.pk: D("6"), libro.pk: D("3")})
        segunda = servicios.recibir(o, self.comprador, {tornillo.pk: D("6"), libro.pk: D("3")})
        o.refresh_from_db()
        self.assertEqual((segunda.numero, o.estado), (2, Estado.RECIBIDA))
        self.assertIsNotNone(o.recibida_el)

    def test_no_recibe_mas_de_lo_que_falta(self):
        o = self.enviada()
        p = o.partidas.get()
        servicios.recibir(o, self.comprador, {p.pk: D("8")})
        with self.assertRaises(ValidationError) as error:
            servicios.recibir(o, self.comprador, {p.pk: D("3")})
        self.assertIn(f"cantidad_{p.pk}", error.exception.message_dict)
        self.assertIn("solo falta recibir 2", error.exception.message_dict[f"cantidad_{p.pk}"][0])
        self.assertEqual(o.recepciones.count(), 1)

    def test_sin_cantidades_o_fecha_futura(self):
        from datetime import timedelta

        from django.utils import timezone

        o = self.enviada()
        with self.assertRaises(ValidationError):
            servicios.recibir(o, self.comprador, {o.partidas.get().pk: 0})
        with self.assertRaises(ValidationError) as error:
            servicios.recibir(
                o, self.comprador, {o.partidas.get().pk: 1}, fecha=timezone.localdate() + timedelta(days=1)
            )
        self.assertIn("fecha", error.exception.message_dict)

    def test_revertir_deja_historia(self):
        o = self.recibida("4")
        r = o.recepciones.get()
        with self.assertRaises(ValidationError):
            servicios.revertir_recepcion(r, self.comprador, "")
        servicios.revertir_recepcion(r, self.comprador, "Se contó mal")
        r.refresh_from_db()
        o.refresh_from_db()
        self.assertEqual((r.estado, r.motivo_reversion), (EstadoRecepcion.REVERTIDA, "Se contó mal"))
        self.assertEqual(o.estado, Estado.ENVIADA)
        self.assertEqual(servicios.recibido_por_partida(o), {})
        with self.assertRaises(servicios.TransicionInvalida):
            servicios.revertir_recepcion(r, self.comprador, "otra vez")

    def test_valor_recibido_sale_de_impuestos(self):
        o = self.recibida("4")
        self.assertEqual(servicios.valor_recibido(o).total, D("232.00"))


@override_settings(DJANGOM={**AJUSTES, "COMPRAS_INVENTARIO": True})
class InventarioTest(Base):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.central = Almacen.objects.create(nombre="Central", clave="CEN", por_defecto=True)
        cls.tienda = Almacen.objects.create(nombre="Tienda", clave="T1")

    def existencia(self, producto=None, almacen=None):
        return Existencia.objects.get(producto=producto or self.tornillo, almacen=almacen or self.central)

    def test_entrada_al_costo_de_la_partida(self):
        o = self.recibida("4")
        e = self.existencia()
        self.assertEqual((e.cantidad, e.costo_promedio), (D("4"), D("50")))
        pr = PartidaRecepcion.objects.get(recepcion__orden=o)
        mov = Movimiento.objects.get(pk=pr.movimiento["pk"])
        self.assertEqual((mov.tipo, mov.cantidad, mov.costo_unitario), ("entrada", D("4"), D("50")))
        self.assertEqual(mov.referencia_id, str(o.pk))

    def test_costo_promedio_con_descuento_y_otra_orden(self):
        self.recibida("4")
        o = self.enviada([partida(self.tornillo, "6", "60", descuento_porcentaje=D("10"))])
        servicios.recibir(o, self.comprador, {o.partidas.get().pk: D("6")})
        e = self.existencia()
        # (4 × 50 + 6 × 54) / 10 = 52.40
        self.assertEqual((e.cantidad, e.costo_promedio), (D("10"), D("52.4")))

    def test_orden_en_dolares_entra_en_pesos(self):
        o = self.enviada([partida(self.tornillo, "2", "2.5")], moneda="USD", tipo_cambio=D("18.5"))
        servicios.recibir(o, self.comprador, {o.partidas.get().pk: D("2")})
        self.assertEqual(self.existencia().costo_promedio, D("46.25"))

    def test_costo_real_de_la_factura(self):
        """T2-04, coebsa e120109: la factura trae otro costo que el pactado; entra a ese costo y la orden no cambia."""
        self.recibida("4")
        o = self.enviada([partida(self.tornillo, "6", "60")])
        pk = o.partidas.get().pk
        servicios.recibir(o, self.comprador, {pk: D("6")}, costos={pk: "55.5"})
        pr = PartidaRecepcion.objects.get(recepcion__orden=o)
        self.assertEqual(pr.costo_unitario, D("55.5"))
        self.assertEqual(Movimiento.objects.get(pk=pr.movimiento["pk"]).costo_unitario, D("55.5"))
        # (4 × 50 + 6 × 55.50) / 10 = 53.30
        e = self.existencia()
        self.assertEqual((e.cantidad, e.costo_promedio), (D("10"), D("53.3")))
        self.assertEqual(o.partidas.get().costo_unitario, D("60"))

    def test_costo_real_en_dolares_y_en_cero(self):
        """T2-04: el costo de la factura va en la moneda de la orden; cero es válido (muestra sin cargo)."""
        o = self.enviada([partida(self.tornillo, "2", "2.5"), partida(self.flete, "2", "3")], moneda="USD",
                         tipo_cambio=D("18.5"))  # fmt: skip
        t, u = (p.pk for p in o.partidas.order_by("orden"))
        servicios.recibir(o, self.comprador, {t: D("2"), u: D("2")}, costos={t: D("2.75"), u: D("0")})
        costos = dict(PartidaRecepcion.objects.values_list("partida_id", "costo_unitario"))
        self.assertEqual(costos, {t: D("50.875"), u: D("0")})

    def test_costo_real_invalido_no_recibe_nada(self):
        """T2-04: costo negativo, de otra orden o que no es número: error por partida y nada entra."""
        o = self.enviada([partida(self.tornillo, "2")])
        pk = o.partidas.get().pk
        otra = self.enviada([partida(self.tornillo, "1")]).partidas.get().pk
        with self.assertRaises(ValidationError) as error:
            servicios.recibir(o, self.comprador, {pk: D("2")}, costos={pk: D("-1"), otra: D("5")})
        self.assertEqual(
            error.exception.message_dict,
            {f"costo_{pk}": ["El costo no puede ser negativo."], f"costo_{otra}": ["Esa partida no es de esta orden."]},
        )
        with self.assertRaises(ValidationError):
            servicios.recibir(o, self.comprador, {pk: D("2")}, costos={pk: "abc"})
        self.assertFalse(PartidaRecepcion.objects.exists())
        self.assertFalse(Existencia.objects.exists())

    def test_almacen_de_la_orden_y_servicio_no_entra(self):
        o = self.enviada([partida(self.tornillo, "2"), partida(self.flete, "1")], almacen_id=self.tienda.pk)
        servicios.recibir(o, self.comprador, {p.pk: p.cantidad for p in o.partidas.all()})
        self.assertEqual(self.existencia(almacen=self.tienda).cantidad, D("2"))
        self.assertFalse(Existencia.objects.filter(producto=self.flete).exists())
        self.assertEqual(Movimiento.objects.count(), 1)

    def test_revertir_saca_lo_que_entro(self):
        o = self.recibida("4")
        servicios.revertir_recepcion(o.recepciones.get(), self.comprador, "Se devolvió")
        self.assertEqual(self.existencia().cantidad, D("0"))
        self.assertEqual(Movimiento.objects.filter(revierte__isnull=False).count(), 1)

    def test_no_revierte_si_las_piezas_ya_salieron(self):
        from djangom.inventario import servicios as inventario

        o = self.recibida("4")
        inventario.salida(self.tornillo, self.central, 3, usuario=self.comprador)
        with self.assertRaises(ValidationError):
            servicios.revertir_recepcion(o.recepciones.get(), self.comprador, "Se devolvió")
        self.assertTrue(o.recepciones.get().vigente)

    def test_la_entrada_de_una_recepcion_no_se_revierte_desde_inventario(self):
        """Revisión de corrección: revertir desde inventario la entrada de una recepción dejaba la existencia en cero
        con la recepción registrada, y después ni revertir_recepcion ni cancelar podían."""
        from djangom.inventario import servicios as inventario

        o = self.recibida("10")
        pr = PartidaRecepcion.objects.get(recepcion__orden=o)
        mov = Movimiento.objects.get(pk=pr.movimiento["pk"])
        self.assertIn("es de la recepción 1 de OC-", inventario.documento_que_revierte(mov))
        with self.assertRaisesMessage(ValidationError, "revierte la recepción desde compras"):
            inventario.revertir(mov, self.gerente, "Se capturó dos veces")
        self.assertEqual(self.existencia().cantidad, D("10"))
        servicios.revertir_recepcion(o.recepciones.get(), self.comprador, "Se devolvió")
        self.assertEqual(self.existencia().cantidad, D("0"))
        servicios.cancelar(o, self.comprador, "Ya no")

    def test_entradas_y_reversos_en_orden_de_producto(self):
        """Revisión de corrección: las entradas iban en el orden de las partidas; dos recepciones con los mismos
        productos en orden inverso se esperaban una a la otra (deadlock en Postgres)."""
        from unittest import mock

        from djangom.compras import inventario as enganche
        from djangom.inventario import servicios as inventario

        llamadas = []

        def entrada(producto, *args, **kwargs):
            llamadas.append(("entrada", producto.pk))
            return inventario.entrada(producto, *args, **kwargs)

        def revertir(movimiento, *args, **kwargs):
            llamadas.append(("revertir", movimiento.producto_id))
            return inventario.revertir(movimiento, *args, **kwargs)

        falso = mock.Mock(entrada=entrada, revertir=revertir)
        o = self.enviada([partida(self.libro, "2"), partida(self.tornillo, "3")])
        orden = sorted([self.libro.pk, self.tornillo.pk])
        with mock.patch.object(enganche, "_servicios", return_value=falso):
            servicios.recibir(o, self.comprador, {p.pk: p.cantidad for p in o.partidas.all()})
            self.assertEqual(llamadas, [("entrada", pk) for pk in orden])
            llamadas.clear()
            servicios.revertir_recepcion(o.recepciones.get(), self.comprador, "Se devolvió")
            self.assertEqual(llamadas, [("revertir", pk) for pk in orden])

    def test_recepcion_bloquea_todas_las_existencias_antes_del_folio(self):
        """Consejo final 2026-10-16: cada entrada bloqueaba su existencia y luego el consecutivo de la serie
        «inventario»; con varias partidas, la recepción esperaba la existencia del siguiente producto teniendo el
        consecutivo, y un movimiento de ese producto cerraba el ciclo (deadlock en Postgres)."""
        from .test_inventario import candados, existencias_antes_del_folio

        o = self.enviada([partida(self.libro, "2"), partida(self.tornillo, "3")])
        with candados() as pedidos:
            servicios.recibir(o, self.comprador, {p.pk: p.cantidad for p in o.partidas.all()})
        self.assertEqual(
            existencias_antes_del_folio(pedidos),
            {(self.libro.pk, self.central.pk), (self.tornillo.pk, self.central.pk)},
        )

    def test_apagado_no_mueve_inventario(self):
        with self.settings(DJANGOM=AJUSTES):
            self.recibida("4")
        self.assertFalse(Movimiento.objects.exists())


@skipUnless(_admite_hilos("hilos"), "La base «hilos» tiene que ser Postgres o SQLite en archivo.")
@override_settings(DATABASE_ROUTERS=["tests.test_inventario_hilos.TodoAHilos"], DJANGOM=AJUSTES)
class RouterTest(TransactionTestCase):
    """Consejo final 2026-10-16, bloqueo 11: compras abría `transaction.atomic()` en «default» aunque el router mande la
    escritura a otra base, así que los candados quedaban fuera de transacción y nada era todo o nada. Como ventas y
    pagos, cada transacción va en la base de escritura del router."""

    databases = {"hilos"}

    def test_el_ciclo_de_la_orden_en_la_base_del_router(self):
        usuario = get_user_model().objects.create_user("comprador", password="x")
        proveedor = Contacto.objects.create(nombre="Proveedora", es_cliente=False, es_proveedor=True,
                                            rfc="PRV020202CD3")  # fmt: skip
        tornillo = Producto.objects.create(codigo="T-1", nombre="Tornillo", costo=D("50"))
        orden = servicios.guardar_borrador(None, usuario, {"proveedor": proveedor}, [partida(tornillo, "10")])
        orden = servicios.guardar_borrador(orden, usuario, {"notas": "Urgente"}, None)
        orden = servicios.enviar(orden, usuario)
        servicios.recibir(orden, usuario, {orden.partidas.get().pk: D("4")})
        factura = servicios.registrar_factura(
            usuario, {"proveedor": proveedor, "folio": "B-9", "fecha": timezone.localdate(), "total": "232.00",
                      "traslados": "32.00"}, ordenes=[orden],
        )  # fmt: skip
        servicios.cancelar_factura(factura, usuario, "Se capturó mal")
        otra = servicios.cancelar(
            servicios.guardar_borrador(None, usuario, {"proveedor": proveedor}, [partida(tornillo, "1")]), usuario, "No"
        )
        self.assertEqual(otra.estado, Estado.CANCELADA)

    def test_correo_que_falla_no_deja_la_orden_enviada(self):
        """La transacción de enviar_por_correo iba en «default»: con el router en otra base, `enviar` confirmaba solo
        y un correo que fallaba dejaba la orden enviada sin haberse mandado."""
        from unittest import mock

        from djangom.compras import documentos

        usuario = get_user_model().objects.create_user("comprador", password="x")
        proveedor = Contacto.objects.create(nombre="Proveedora", es_cliente=False, es_proveedor=True)
        tornillo = Producto.objects.create(codigo="T-1", nombre="Tornillo", costo=D("50"))
        orden = servicios.guardar_borrador(None, usuario, {"proveedor": proveedor}, [partida(tornillo, "1")])
        with (
            mock.patch.object(documentos, "pdf_de", return_value=b"%PDF"),
            mock.patch.object(documentos.correo, "enviar_pdf", side_effect=OSError("SMTP caído")),
            self.assertRaises(OSError),
        ):
            documentos.enviar_por_correo(orden, usuario, "a@proveedora.test", "Orden", "Va la orden")
        orden.refresh_from_db()
        self.assertEqual(orden.estado, Estado.BORRADOR)
