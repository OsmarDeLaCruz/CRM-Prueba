"""djangom.pagos, escritura: reparto todo o nada, no sobrepasar saldos, anticipos y su aplicación, devoluciones,
reversos que dejan todo cuadrado, la tabla que solo se inserta, idempotencia, auditoría y pagos a proveedores.

Origen de las reglas (2romano, PROJECT_STATUS 2026-10-14 y reporte de stack): cobros que no dejaban fila en
`payments` (el anticipo en una columna del pedido), y una corrección de abono pisada por una copia vieja.
"""

import uuid
from datetime import date, timedelta
from unittest import mock

from django.contrib.admin.sites import site
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import RequestFactory
from django.utils import timezone

from djangom.auditoria import historial
from djangom.pagos import servicios as pagos
from djangom.pagos.models import Pago, Tipo
from djangom.ventas import servicios as ventas

from .pagos_base import Base, D, partida


class CobroTest(Base):
    def setUp(self):
        self.a = self.pedido_de(20)  # 1000
        self.b = self.pedido_de(10)  # 500

    def test_reparto_en_dos_pedidos_es_un_recibo(self):
        filas = pagos.registrar_cobro(
            self.cliente, "1200", documentos=[(self.a, "1000"), (self.b, "200")], forma_pago="03",
            referencia="SPEI 123", usuario=self.cobrador,
        )  # fmt: skip
        self.assertEqual(len(filas), 2)
        self.assertEqual({f.folio for f in filas}, {"REC-00001"})
        self.assertEqual(len({f.grupo for f in filas}), 1)
        self.assertEqual([f.tipo for f in filas], [Tipo.LIQUIDACION, Tipo.ABONO])
        self.assertEqual(pagos.saldo_de(self.a), D("0"))
        self.assertEqual(pagos.saldo_de(self.b), D("300"))
        self.assertTrue(all(f.en_caja and f.forma_pago == "03" for f in filas))

    def test_todo_o_nada(self):
        with self.assertRaises(ValidationError) as error:
            pagos.registrar_cobro(self.cliente, "1600", documentos=[(self.a, "1000"), (self.b, "600")])
        self.assertIn(f"documento-{self.b.pk}", error.exception.message_dict)
        self.assertIn("solo debe $500.00", str(error.exception))
        self.assertEqual(Pago.objects.count(), 0)
        self.assertEqual(pagos.saldo_de(self.a), D("1000"))
        # El folio no se gastó: sin huecos.
        filas = pagos.registrar_cobro(self.cliente, "100", documentos=[(self.a, "100")])
        self.assertEqual(filas[0].folio, "REC-00001")

    def test_no_sobrepasa_el_saldo_con_cobros_sucesivos(self):
        pagos.registrar_cobro(self.cliente, "800", documentos=[(self.a, "800")])
        with self.assertRaises(ValidationError):
            pagos.registrar_cobro(self.cliente, "300", documentos=[(self.a, "300")])
        pagos.registrar_cobro(self.cliente, "200", documentos=[(self.a, "200")])
        self.assertEqual(pagos.saldo_de(self.a), D("0"))
        self.assertEqual(Pago.objects.get(monto=D("200")).tipo, Tipo.LIQUIDACION)

    def test_lo_que_sobra_es_error_salvo_anticipo(self):
        with self.assertRaises(ValidationError) as error:
            pagos.registrar_cobro(self.cliente, "1200", documentos=[(self.a, "1000")])
        self.assertIn("Sobran $200.00", str(error.exception))
        filas = pagos.registrar_cobro(self.cliente, "1200", documentos=[(self.a, "1000")], anticipo=True)
        self.assertEqual([f.tipo for f in filas], [Tipo.LIQUIDACION, Tipo.ANTICIPO])
        self.assertFalse(filas[1].tiene_documento)
        self.assertEqual(pagos.saldo_de_contacto(self.cliente).a_favor, D("200"))

    def test_documentos_que_no_se_pueden_cobrar(self):
        otro = self.pedido_de(4, cliente=self.otro_cliente)
        cotizacion = self.venta([partida(self.libro, "2")])
        cancelado = ventas.cancelar(self.pedido_de(2), self.vendedor, "No lo quiso")
        dolares = self.pedido_de(2, moneda="USD", tipo_cambio=D("18"), precio="3")
        casos = [(otro, "es de otro contacto"), (cotizacion, "no tiene saldo"), (cancelado, "no tiene saldo"),
                 (dolares, "está en USD")]  # fmt: skip
        for doc, texto in casos:
            with self.subTest(doc=doc), self.assertRaisesMessage(ValidationError, texto):
                pagos.registrar_cobro(self.cliente, "10", documentos=[(doc, "10")])
        with self.assertRaisesMessage(ValidationError, "dos veces"):
            pagos.registrar_cobro(self.cliente, "20", documentos=[(self.a, "10"), (self.a, "10")])
        self.assertEqual(Pago.objects.count(), 0)

    def test_montos_y_fechas_invalidos(self):
        casos = [("0", "mayor que cero"), ("-5", "mayor que cero"), ("1.234", "2 decimales"), ("abc", "no es un número"),
                 ("1e30", "demasiado grande"), ("1" + "0" * 30, "demasiado grande"), ("1e40", "demasiado grande"),
                 ("NaN", "no es un número"), ("Infinity", "no es un número"), ("-0", "mayor que cero")]  # fmt: skip
        for monto, texto in casos:
            with self.subTest(monto=monto), self.assertRaisesMessage(ValidationError, texto):
                pagos.registrar_cobro(self.cliente, monto, documentos=[(self.a, None)])
        manana = timezone.localdate() + timedelta(days=1)
        with self.assertRaisesMessage(ValidationError, "fecha futura"):
            pagos.registrar_cobro(self.cliente, "10", documentos=[(self.a, "10")], fecha=manana)
        viejo = self.pedido_de(2, aceptado=date(2026, 3, 1))
        with self.assertRaisesMessage(ValidationError, "no puede ser de antes"):
            pagos.registrar_cobro(self.cliente, "10", documentos=[(viejo, "10")], fecha=date(2026, 2, 1))
        with self.assertRaisesMessage(ValidationError, "Elige a qué documentos"):
            pagos.registrar_cobro(self.cliente, "10")

    def test_repartir_va_del_que_vence_primero(self):
        tarde = self.pedido_de(4, aceptado=date(2026, 1, 1), dias_credito=60)  # 200, vence 2-mar
        pronto = self.pedido_de(6, aceptado=date(2026, 1, 1), dias_credito=10)  # 300, vence 11-ene
        reparto = pagos.repartir(self.cliente, "400", documentos=[(pronto, None), (tarde, None)])
        self.assertEqual([(f.documento, f.monto, f.queda) for f in reparto.filas],
                         [(pronto, D("300"), D("0")), (tarde, D("100"), D("100"))])  # fmt: skip
        with self.assertRaisesMessage(ValidationError, "Sobran $300.00"):
            pagos.repartir(self.cliente, "2300")
        auto = pagos.repartir(self.cliente, "2300", anticipo=True)
        self.assertEqual([f.documento for f in auto.filas], [pronto, tarde, self.a, self.b])
        self.assertEqual((auto.aplicado, auto.anticipo), (D("2000"), D("300")))
        self.assertEqual(pagos.repartir(self.cliente, "2300", documentos=[], anticipo=True).anticipo, D("2300"))
        self.assertEqual(Pago.objects.count(), 0)

    def test_el_mismo_grupo_no_cobra_dos_veces(self):
        import uuid

        grupo = uuid.uuid4()
        primero = pagos.registrar_cobro(self.cliente, "100", documentos=[(self.a, "100")], grupo=grupo)
        segundo = pagos.registrar_cobro(self.cliente, "100", documentos=[(self.a, "100")], grupo=grupo)
        self.assertEqual([p.pk for p in primero], [p.pk for p in segundo])
        self.assertEqual(pagos.saldo_de(self.a), D("900"))

    def test_auditoria_en_la_fila_y_en_la_venta(self):
        filas = pagos.registrar_cobro(self.cliente, "300", documentos=[(self.a, "300")], usuario=self.cobrador)
        self.assertEqual(historial(filas[0]).count(), 1)
        notas = [r.nota for r in historial(self.a)]
        self.assertIn("Cobro REC-00001: $300.00 MXN", notas)


class AnticipoTest(Base):
    def setUp(self):
        self.a = self.pedido_de(10)  # 500
        self.anticipo = pagos.registrar_cobro(self.cliente, "300", anticipo=True, usuario=self.cobrador)[0]

    def caja(self):
        return sum(p.monto for p in Pago.objects.caja())

    def test_aplicar_mueve_saldo_sin_mover_caja(self):
        sale, entra = pagos.aplicar_anticipo(self.anticipo, self.a, "200", self.cobrador)
        self.assertEqual((sale.tipo, sale.monto, sale.en_caja), (Tipo.APLICACION, D("-200"), False))
        self.assertEqual((entra.tipo, entra.monto, entra.venta), (Tipo.ABONO, D("200"), self.a))
        self.assertEqual(sale.grupo, entra.grupo)
        self.assertEqual(pagos.saldo_de(self.a), D("300"))
        self.assertEqual(pagos.disponible_de(self.anticipo), D("100"))
        self.assertEqual(pagos.saldo_de_contacto(self.cliente).a_favor, D("100"))
        self.assertEqual(self.caja(), D("300"))

    def test_no_aplica_de_mas(self):
        with self.assertRaisesMessage(ValidationError, "quedan $300.00"):
            pagos.aplicar_anticipo(self.anticipo, self.a, "350")
        chico = self.pedido_de(2)  # 100
        with self.assertRaisesMessage(ValidationError, "solo debe $100.00"):
            pagos.aplicar_anticipo(self.anticipo, chico, "150")
        pagos.aplicar_anticipo(self.anticipo, chico, "100")
        self.assertEqual(pagos.saldo_de(chico), D("0"))
        self.assertEqual(Pago.objects.filter(venta=chico).get().tipo, Tipo.LIQUIDACION)
        with self.assertRaisesMessage(ValidationError, "Solo se aplica un anticipo"):
            pagos.aplicar_anticipo(Pago.objects.get(venta=chico), self.a, "1")

    def test_revertir_la_aplicacion_revierte_la_pareja(self):
        sale, entra = pagos.aplicar_anticipo(self.anticipo, self.a, "200")
        reversos = pagos.revertir(entra, "Era de otro pedido", self.tesorero)
        self.assertEqual(sorted(r.monto for r in reversos), [D("-200"), D("200")])
        self.assertEqual({r.revierte_id for r in reversos}, {sale.pk, entra.pk})
        self.assertEqual(len({r.folio for r in reversos}), 1)
        self.assertEqual(pagos.saldo_de(self.a), D("500"))
        self.assertEqual(pagos.disponible_de(self.anticipo), D("300"))
        self.assertEqual(self.caja(), D("300"))
        with self.assertRaisesMessage(ValidationError, "ya estaba revertido"):
            pagos.revertir(sale, "otra vez", self.tesorero)

    def test_anticipo_aplicado_no_se_revierte_hasta_revertir_su_aplicacion(self):
        _, entra = pagos.aplicar_anticipo(self.anticipo, self.a, "200")
        with self.assertRaisesMessage(ValidationError, "revierte primero"):
            pagos.revertir(self.anticipo, "Cheque sin fondos", self.tesorero)
        pagos.revertir(entra, "Primero esto", self.tesorero)
        pagos.revertir(self.anticipo, "Cheque sin fondos", self.tesorero)
        self.assertEqual(pagos.disponible_de(self.anticipo), D("0"))
        self.assertEqual(pagos.saldo_de_contacto(self.cliente).a_favor, D("0"))
        self.assertEqual(self.caja(), D("0"))
        with self.assertRaisesMessage(ValidationError, "ya no tiene saldo"):
            pagos.aplicar_anticipo(self.anticipo, self.a, "1")

    def test_devolucion_del_saldo_a_favor(self):
        segundo = pagos.registrar_cobro(self.cliente, "100", anticipo=True)[0]
        with self.assertRaisesMessage(ValidationError, "El saldo a favor es de $400.00"):
            pagos.registrar_devolucion(self.cliente, "401")
        filas = pagos.registrar_devolucion(self.cliente, "350", forma_pago="03", usuario=self.tesorero)
        self.assertEqual([(f.anticipo, f.monto) for f in filas], [(self.anticipo, D("-300")), (segundo, D("-50"))])
        self.assertTrue(all(f.en_caja and f.tipo == Tipo.DEVOLUCION for f in filas))
        self.assertEqual(pagos.saldo_de_contacto(self.cliente).a_favor, D("50"))
        self.assertEqual(self.caja(), D("50"))


class ReversoTest(Base):
    def setUp(self):
        self.a = self.pedido_de(20)  # 1000
        self.b = self.pedido_de(10)  # 500
        self.recibo = pagos.registrar_cobro(
            self.cliente, "900", documentos=[(self.a, "600"), (self.b, "200")], anticipo=True
        )

    def test_reverso_de_una_fila(self):
        reverso = pagos.revertir(self.recibo[0], "Se capturó en el pedido equivocado", self.tesorero)[0]
        self.assertEqual((reverso.tipo, reverso.monto, reverso.venta), (Tipo.REVERSO, D("-600"), self.a))
        self.assertEqual(reverso.revierte, self.recibo[0])
        self.assertEqual(reverso.notas, "Se capturó en el pedido equivocado")
        self.assertEqual(reverso.folio, "REC-00002")
        self.assertEqual(pagos.saldo_de(self.a), D("1000"))
        self.assertEqual(pagos.saldo_de(self.b), D("300"))
        self.recibo[0].refresh_from_db()
        self.assertTrue(self.recibo[0].revertido)
        with self.assertRaisesMessage(ValidationError, "Un reverso no se revierte"):
            pagos.revertir(reverso, "deshacer", self.tesorero)
        with self.assertRaisesMessage(ValidationError, "motivo"):
            pagos.revertir(self.recibo[1], "  ", self.tesorero)

    def test_reverso_del_recibo_completo_deja_todo_cuadrado(self):
        reversos = pagos.revertir_recibo(self.recibo[0].grupo, "Cheque devuelto", self.tesorero)
        self.assertEqual(len(reversos), 3)
        self.assertEqual(len({(r.folio, r.grupo) for r in reversos}), 1)
        self.assertEqual(pagos.saldo_de(self.a), D("1000"))
        self.assertEqual(pagos.saldo_de(self.b), D("500"))
        saldo = pagos.saldo_de_contacto(self.cliente)
        self.assertEqual((saldo.por_cobrar, saldo.a_favor), (D("1500"), D("0")))
        self.assertEqual(sum(p.monto for p in Pago.objects.all()), D("0"))
        with self.assertRaisesMessage(ValidationError, "nada que revertir"):
            pagos.revertir_recibo(self.recibo[0].grupo, "otra vez", self.tesorero)

    def test_devolucion_de_un_pedido_cancelado(self):
        pagos.revertir(self.recibo[1], "Era de A", self.tesorero)
        ventas.cancelar(self.b, self.vendedor, "Se canceló")
        self.b.refresh_from_db()
        pagos.revertir(self.recibo[2], "Va al pedido", self.tesorero)
        nuevo = self.pedido_de(4)
        cancelado = pagos.registrar_cobro(self.cliente, "200", documentos=[(nuevo, "200")])[0]
        ventas.cancelar(nuevo, self.vendedor, "Ya no")
        nuevo.refresh_from_db()
        self.assertEqual(pagos.saldo_de(nuevo), D("-200"))
        self.assertEqual(pagos.saldo_de_contacto(self.cliente).a_favor, D("200"))
        with self.assertRaisesMessage(ValidationError, "hay $200.00 pagados de más"):
            pagos.registrar_devolucion(self.cliente, "250", documento=nuevo)
        # Revisión de corrección: con documento no se comparaba la moneda y salía una devolución en USD de un pedido en MXN.
        with self.assertRaisesMessage(ValidationError, "está en MXN"):
            pagos.registrar_devolucion(self.cliente, "200", documento=nuevo, moneda="USD")
        self.assertFalse(Pago.objects.filter(tipo=Tipo.DEVOLUCION).exists())
        devolucion = pagos.registrar_devolucion(self.cliente, "200", documento=nuevo, usuario=self.tesorero)[0]
        self.assertEqual((devolucion.monto, devolucion.venta, devolucion.tipo), (D("-200"), nuevo, Tipo.DEVOLUCION))
        self.assertEqual(pagos.saldo_de(nuevo), D("0"))
        self.assertNotEqual(cancelado.pk, devolucion.pk)


class SoloSeInsertaTest(Base):
    def setUp(self):
        self.a = self.pedido_de(4)
        self.pago = pagos.registrar_cobro(self.cliente, "100", documentos=[(self.a, "100")])[0]

    def test_el_modelo_rechaza_editar_y_borrar(self):
        self.pago.monto = D("50")
        with self.assertRaisesMessage(TypeError, "no se edita"):
            self.pago.save()
        with self.assertRaisesMessage(TypeError, "no se borra"):
            self.pago.delete()
        with self.assertRaisesMessage(TypeError, "no se edita"):
            Pago.objects.filter(pk=self.pago.pk).update(monto=D("1"))
        with self.assertRaisesMessage(TypeError, "no se borra"):
            Pago.objects.all().delete()
        self.assertEqual(Pago.objects.get().monto, D("100"))

    def test_el_admin_solo_consulta(self):
        admin = site._registry[Pago]
        request = RequestFactory().get("/")
        request.user = self.gerente
        self.assertFalse(admin.has_add_permission(request))
        self.assertFalse(admin.has_change_permission(request, self.pago))
        self.assertFalse(admin.has_delete_permission(request, self.pago))

    def test_la_base_rechaza_signos_que_no_cuadran(self):
        base = {"folio": "X", "direccion": "cobro", "contacto": self.cliente}
        casos = [
            {"tipo": Tipo.ABONO, "monto": D("-1"), "venta": self.a},
            {"tipo": Tipo.ANTICIPO, "monto": D("5"), "venta": self.a},
            {"tipo": Tipo.ABONO, "monto": D("5")},
            {"tipo": Tipo.DEVOLUCION, "monto": D("5")},
            {"tipo": Tipo.REVERSO, "monto": D("-5")},
            {"tipo": Tipo.APLICACION, "monto": D("-5")},
            {"tipo": Tipo.ANTICIPO, "monto": D("0")},
        ]
        for caso in casos:
            with self.subTest(caso=caso), self.assertRaises(IntegrityError), transaction.atomic():
                Pago.objects.create(**base, **caso)


class ProveedorTest(Base):
    def test_pago_a_proveedor(self):
        filas = pagos.registrar_pago_a_proveedor(
            self.proveedor, "2500", anticipo=True, forma_pago="03", usuario=self.tesorero
        )
        self.assertEqual((filas[0].folio, filas[0].direccion, filas[0].tipo), ("PAG-00001", "pago", Tipo.ANTICIPO))
        saldo = pagos.saldo_de_contacto(self.proveedor, "pago")
        self.assertEqual((saldo.por_cobrar, saldo.a_favor), (D("0"), D("2500")))
        self.assertEqual(pagos.saldo_de_contacto(self.proveedor).a_favor, D("0"))
        with self.assertRaisesMessage(ValidationError, "no está marcado como proveedor"):
            pagos.registrar_pago_a_proveedor(self.cliente, "10", anticipo=True)

    def test_un_pedido_no_se_paga_como_proveedor(self):
        self.cliente.es_proveedor = True
        a = self.pedido_de(2)
        with self.assertRaisesMessage(ValidationError, "no es de este lado"):
            pagos.registrar_pago_a_proveedor(self.cliente, "10", documentos=[(a, "10")])


class EnvioGemeloTest(Base):
    """El doble envío con el mismo `grupo` (consejo 2026-10-16, bloqueos 1 y 2): el gemelo puede terminar mientras este
    espera el candado del contacto, así que el grupo se revisa otra vez ya con el candado. En SQLite con IMMEDIATE los
    hilos no lo muestran (serializa desde el BEGIN); en Postgres sí. Aquí el gemelo corre dentro de esa espera."""

    def setUp(self):
        self.a = self.pedido_de(20)  # 1000
        self.anticipo = pagos.registrar_cobro(self.cliente, "500", anticipo=True)[0]

    def con_gemelo(self, funcion):
        """Corre `funcion` y, en su primer intento de bloquear al contacto, corre antes otra vez `funcion` completa."""
        real = pagos._bloquear_contacto
        llamadas = []

        def bloquear(contacto):
            if not llamadas:
                llamadas.append(contacto)
                with mock.patch.object(pagos, "_bloquear_contacto", real):
                    llamadas.append(funcion())
            return real(contacto)

        with mock.patch.object(pagos, "_bloquear_contacto", bloquear):
            return llamadas, funcion()

    def test_devolucion_gemela_devuelve_una_vez(self):
        grupo = uuid.uuid4()
        llamadas, filas = self.con_gemelo(lambda: pagos.registrar_devolucion(self.cliente, "200", grupo=grupo))
        self.assertEqual([p.pk for p in filas], [p.pk for p in llamadas[1]])
        self.assertEqual(Pago.objects.filter(tipo=Tipo.DEVOLUCION).count(), 1)
        self.assertEqual(pagos.disponible_de(self.anticipo), D("300"))

    def test_aplicacion_gemela_aplica_una_vez(self):
        grupo = uuid.uuid4()
        llamadas, filas = self.con_gemelo(lambda: pagos.aplicar_anticipo(self.anticipo, self.a, "200", grupo=grupo))
        self.assertEqual([p.pk for p in filas], [p.pk for p in llamadas[1]])
        self.assertEqual(pagos.saldo_de(self.a), D("800"))
        self.assertEqual(pagos.disponible_de(self.anticipo), D("300"))

    def test_reenvio_de_la_aplicacion_con_el_mismo_grupo(self):
        grupo = uuid.uuid4()
        primero = pagos.aplicar_anticipo(self.anticipo, self.a, "200", grupo=grupo)
        segundo = pagos.aplicar_anticipo(self.anticipo, self.a, "200", grupo=grupo)
        self.assertEqual([p.pk for p in primero], [p.pk for p in segundo])
        self.assertEqual({p.grupo for p in primero}, {grupo})
        self.assertEqual(pagos.saldo_de(self.a), D("800"))


class GrupoAcotadoTest(Base):
    """Consejo final 2026-10-16, bloqueos 1 y 3: el `grupo` lo manda el cliente, así que un grupo que ya existe solo
    cuenta como reenvío si es la misma operación (contacto, dirección, tipo y, al aplicar, anticipo, documento y monto).
    Antes `_mismo_grupo` devolvía cualquier fila con ese UUID: éxito falso sin aplicar nada y folios de otro contacto."""

    def setUp(self):
        self.a = self.pedido_de(20)  # 1000
        self.b = self.pedido_de(10)  # 500
        self.anticipo = pagos.registrar_cobro(self.cliente, "500", anticipo=True)[0]

    def test_aplicar_con_el_grupo_de_otra_aplicacion_es_error(self):
        grupo = uuid.uuid4()
        pagos.aplicar_anticipo(self.anticipo, self.a, "200", grupo=grupo)
        with self.assertRaisesMessage(ValidationError, "ya se usó"):
            pagos.aplicar_anticipo(self.anticipo, self.b, "100", grupo=grupo)
        with self.assertRaisesMessage(ValidationError, "ya se usó"):
            pagos.aplicar_anticipo(self.anticipo, self.a, "150", grupo=grupo)
        self.assertEqual(pagos.saldo_de(self.b), D("500"))
        self.assertEqual(pagos.disponible_de(self.anticipo), D("300"))

    def test_aplicar_con_el_grupo_de_un_cobro_es_error(self):
        with self.assertRaisesMessage(ValidationError, "ya se usó"):
            pagos.aplicar_anticipo(self.anticipo, self.a, "200", grupo=self.anticipo.grupo)
        self.assertEqual(pagos.saldo_de(self.a), D("1000"))

    def test_el_grupo_de_otro_contacto_no_filtra_su_folio(self):
        ajeno = pagos.registrar_cobro(self.otro_cliente, "50", anticipo=True)[0]
        for funcion in (
            lambda: pagos.aplicar_anticipo(self.anticipo, self.a, "200", grupo=ajeno.grupo),
            lambda: pagos.registrar_cobro(self.cliente, "50", anticipo=True, grupo=ajeno.grupo),
            lambda: pagos.registrar_devolucion(self.cliente, "50", grupo=ajeno.grupo),
        ):
            with self.assertRaises(ValidationError) as error:
                funcion()
            self.assertNotIn(ajeno.folio, str(error.exception))
        self.assertEqual(pagos.saldo_de(self.a), D("1000"))
        self.assertEqual(pagos.disponible_de(self.anticipo), D("500"))

    def test_cobro_con_el_grupo_de_una_devolucion_es_error(self):
        devolucion = pagos.registrar_devolucion(self.cliente, "100")
        with self.assertRaisesMessage(ValidationError, "ya se usó"):
            pagos.registrar_cobro(self.cliente, "100", documentos=[(self.a, "100")], grupo=devolucion[0].grupo)
        self.assertEqual(pagos.saldo_de(self.a), D("1000"))

    def test_reenvio_del_cobro_que_liquido_sin_documentos_pendientes(self):
        """Bloqueo 2: el reenvío ya no trae el documento liquidado; antes fallaba con «Elige a qué documentos»."""
        grupo = uuid.uuid4()
        primero = pagos.registrar_cobro(self.cliente, "500", documentos=[(self.b, "500")], grupo=grupo)
        segundo = pagos.registrar_cobro(self.cliente, "500", documentos=[], grupo=grupo)
        self.assertEqual([p.pk for p in primero], [p.pk for p in segundo])


class DocumentosRequeridoTest(Base):
    def test_check_avisa_sin_djangom_documentos(self):
        """MaxiFum, 2026-11-15: el docstring no decía que el PDF de pagos exige djangom.documentos; sin la app el recibo
        daba TemplateDoesNotExist. El check djangom_pagos.W001 lo avisa."""
        from django.apps import apps
        from django.template.loader import get_template

        from djangom.pagos.apps import _revisar_documentos

        self.assertEqual(_revisar_documentos(), [])
        get_template("djangom/documentos/_emisor_pdf.html")  # la que incluyen recibo_pdf.html y cuenta_pdf.html
        real = apps.is_installed
        with mock.patch.object(apps, "is_installed", side_effect=lambda a: a != "djangom.documentos" and real(a)):
            avisos = _revisar_documentos()
        self.assertEqual([a.id for a in avisos], ["djangom_pagos.W001"])
