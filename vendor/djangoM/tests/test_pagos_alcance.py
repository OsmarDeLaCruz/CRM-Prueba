"""djangom.pagos: hasta dónde llega quien no es de la organización del pago, y las fronteras de captura. Hallazgos del consejo
del 2026-11-06: un pago a persona se abría y se revertía por su `grupo` sin membresía, porque solo miraba el permiso."""

import threading
import uuid
from dataclasses import replace
from types import SimpleNamespace
from unittest import skipUnless

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import connections, transaction
from django.db.models import QuerySet
from django.test import RequestFactory, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from djangom import acciones, contexto
from djangom.pagos import fuentes, saldos, servicios
from djangom.pagos.apps import _seccion_del_contacto
from djangom.pagos.models import Pago, Tipo
from djangom.pagos.vistas_cobro import movimientos_de_caja, pagos_a_proveedores
from djangom.ventas import notas
from djangom.ventas import servicios as ventas
from djangom.ventas.servicios import TransicionInvalida
from tests.organizacion_base import AJUSTES, DosOrganizaciones
from tests.pagos_base import FETCH, Base, D


class BeneficiarioTests(DosOrganizaciones):
    """`uno` solo en A, `dos` solo en B, `ambos` en las dos, `ajeno` en ninguna: todos con «pagos.administrar»."""

    def pago_en_b(self, persona=None):
        with contexto.usar(organizacion=self.b.pk):
            return servicios.registrar_pago_a_persona(persona or self.dos, "5", forma_pago="03")[0]

    def abre(self, usuario, pago) -> int:
        self.client.force_login(usuario)
        return self.client.get(reverse("djangom_pagos:recibo", args=[pago.grupo])).status_code

    def no_llega(self, usuario, pago):
        self.assertEqual(self.abre(usuario, pago), 404)
        pdf = self.client.get(reverse("djangom_pagos:recibo_pdf", args=[pago.grupo]), {"html": "1"})
        self.assertEqual(pdf.status_code, 404)
        with self.assertRaises(acciones.NoEncontrado):
            acciones.ejecutar("pagos.recibo", usuario, {"grupo": pago.grupo}, via="mcp")
        with self.assertRaises(acciones.NoEncontrado):
            acciones.ejecutar("pagos.revertir_recibo", usuario, {"grupo": pago.grupo, "motivo": "Ajeno"}, via="mcp")
        with self.assertRaises(acciones.NoEncontrado):
            acciones.ejecutar("pagos.revertir", usuario, {"id": pago.pk, "motivo": "Ajeno"}, via="mcp")
        self.assertFalse(Pago.objects.filter(tipo=Tipo.REVERSO).exists())

    def test_sin_membresia_no_se_llega_a_un_pago_a_persona(self):
        pago = self.pago_en_b()
        self.no_llega(self.uno, pago)
        self.no_llega(self.ajeno, pago)

    def test_sin_membresia_no_se_llega_a_un_cobro_de_un_contacto_compartido(self):
        """El mismo criterio que el pago a persona: `Contacto` no lleva organización, y verlo no alcanza para su cobro en B."""
        venta = self.pedido_en(self.b, "2")
        self.no_llega(self.uno, self.cobro([(venta, D("100"))])[0])

    def test_en_un_recibo_mixto_cuenta_cada_fila_no_solo_la_primera(self):
        huerfano, de_a = self.huerfano(), self.pedido_en(self.a, "2")
        with contexto.usar(organizacion=self.a.pk):
            filas = self.cobro([(huerfano, D("100")), (de_a, D("100"))], "200")
        self.assertEqual({f.organizacion_id for f in filas}, {None, self.a.pk})
        self.assertIsNone(filas[0].organizacion_id)
        self.assertEqual(self.abre(self.dos, filas[0]), 404)
        self.assertEqual(self.abre(self.uno, filas[0]), 200)

    def test_un_miembro_abre_lo_de_la_organizacion_que_no_tiene_activa(self):
        pago = self.pago_en_b()
        with contexto.usar(organizacion=self.a.pk):
            self.assertEqual(self.abre(self.ambos, pago), 200)
        self.assertEqual(self.abre(self.dos, pago), 200)

    def test_quien_lo_recibio_lo_ve_aunque_ya_no_sea_miembro(self):
        self.assertEqual(self.abre(self.ajeno, self.pago_en_b(self.ajeno)), 200)

    def test_el_administrador_de_la_app_ve_todo(self):
        self.assertEqual(self.abre(self._jefa(), self.pago_en_b()), 200)

    def test_lo_sin_organizacion_lo_siguen_viendo_todas(self):
        pago = servicios.registrar_pago_a_persona(self.dos, "5", origenes=[self.uno])[0]
        self.assertIsNone(pago.organizacion_id)
        self.assertEqual(self.abre(self.uno, pago), 200)

    def test_la_caja_sin_activa_no_trae_pagos_de_otra_organizacion(self):
        pago = self.pago_en_b()
        hoy = timezone.localdate()
        periodo = SimpleNamespace(desde=hoy, hasta=hoy)
        self.assertEqual(list(movimientos_de_caja(self.ajeno, periodo)), [])
        self.assertEqual(list(movimientos_de_caja(self.uno, periodo)), [])
        self.assertEqual(list(movimientos_de_caja(self.dos, periodo)), [pago])
        self.assertEqual(list(movimientos_de_caja(self._jefa(), periodo)), [pago])


class SinMembresiaTests(DosOrganizaciones):
    """Auditoría de seguridad run-1, 2026-11-15, `djangom.pagos.org-membership-bypass-de_organizacion-without-visibles`:
    sin organización activa (`ajeno`, sin membresía, con dos activas), `de_organizacion` no acota nada y los listados y
    saldos de pagos sumaban filas de organizaciones ajenas; ahora pasan por `permisos.visibles(Pago)`."""

    def setUp(self):
        with contexto.usar(organizacion=self.a.pk):
            servicios.registrar_pago_a_proveedor(
                self.proveedora, "30", anticipo=True, forma_pago="03", usuario=self._jefa()
            )
            servicios.registrar_cobro(self.cliente, D("10"), anticipo=True, forma_pago="03", usuario=self._jefa())
        with contexto.usar(organizacion=self.b.pk):
            servicios.registrar_pago_a_proveedor(
                self.proveedora, "40", anticipo=True, forma_pago="03", usuario=self._jefa()
            )
            servicios.registrar_cobro(self.cliente, D("20"), anticipo=True, forma_pago="03", usuario=self._jefa())

    def test_pagos_a_proveedores_sin_membresia(self):
        self.assertFalse(pagos_a_proveedores(self.ajeno, None, None).exists())
        self.assertEqual(sorted(p.monto for p in pagos_a_proveedores(self.uno, None, None)), [D("30")])
        self.assertEqual(pagos_a_proveedores(self._jefa(), None, None).count(), 2)
        hecho = acciones.ejecutar("pagos.proveedores", self.ajeno, {}, via="mcp")
        self.assertEqual(hecho.salida["total"], 0)

    def test_cuenta_del_contacto_sin_membresia(self):
        hecho = acciones.ejecutar("pagos.cuenta", self.ajeno, {"contacto": self.cliente.pk}, via="mcp").salida
        self.assertEqual((hecho["ultimos"], hecho["anticipos"]), ([], []))
        self.assertTrue(all(c["a_favor"] == "0.00" for c in hecho["cuentas"]), hecho["cuentas"])
        request = RequestFactory().get("/")
        request.user = self.ajeno
        seccion = _seccion_del_contacto(request, self.cliente)
        self.assertEqual((list(seccion["ultimos"]), seccion["anticipos"]), ([], []))
        self.assertTrue(all(c["saldo"].a_favor == 0 for c in seccion["cuentas"]))
        request.user = self._jefa()
        self.assertEqual(len(_seccion_del_contacto(request, self.cliente)["anticipos"]), 2)

    def test_estado_de_cuenta_sin_membresia(self):
        self.client.force_login(self.ajeno)
        r = self.client.get(reverse("djangom_pagos:cuenta", args=[self.cliente.pk]), {"periodo": "este_mes"}, **FETCH)
        self.assertEqual(r.json()["movimientos"], [])
        self.assertEqual(r.json()["saldo_final"], "0.00")


@override_settings(DJANGOM={**AJUSTES, "VENTAS_ALCANCE_POR_VENDEDOR": True})
class EstadoDeCuentaPorVendedorTests(DosOrganizaciones):
    """Auditoría de seguridad run-1, 2026-11-15, `pagos.estado_de_cuenta.documentos-sin-alcance-de-venta`: con «solo mis
    ventas», el estado de cuenta listaba (folio, total, liga) y sumaba las ventas de otros vendedores del contacto."""

    def test_solo_las_ventas_que_ve(self):
        suya = self.pedido_en(self.a, "1", usuario=self.ambos)
        ajena = self.pedido_en(self.a, "2")
        self.client.force_login(self.ambos)
        r = self.client.get(reverse("djangom_pagos:cuenta", args=[self.cliente.pk]), {"periodo": "este_mes"}, **FETCH)
        documentos = {m["documento"] for m in r.json()["movimientos"]}
        self.assertIn(str(suya), " ".join(documentos))
        self.assertNotIn(fuentes.fuente_de(ajena).titulo(ajena), documentos)
        self.assertEqual(r.json()["saldo_final"], f"{suya.total:.2f}")
        hecho = acciones.ejecutar("pagos.estado_de_cuenta", self.ambos, {"contacto": self.cliente.pk}, via="mcp").salida
        self.assertEqual(hecho["saldo_final"], f"{suya.total:.2f}")
        self.assertEqual(hecho["saldo_hoy"]["por_cobrar"], f"{suya.total:.2f}")
        jefa = acciones.ejecutar(
            "pagos.estado_de_cuenta", self._jefa(), {"contacto": self.cliente.pk}, via="mcp"
        ).salida
        self.assertEqual(jefa["saldo_final"], f"{suya.total + ajena.total:.2f}")


class GrupoEntreOrganizacionesTests(DosOrganizaciones):
    def pagar(self, org, grupo):
        with contexto.usar(organizacion=org.pk):
            return servicios.registrar_pago_a_persona(self.ambos, "5", forma_pago="03", grupo=grupo)

    def test_el_mismo_grupo_en_otra_organizacion_no_devuelve_el_pago_ajeno(self):
        grupo = uuid.uuid4()
        hecho = self.pagar(self.a, grupo)
        with self.assertRaisesMessage(ValidationError, servicios.OTRO_USO):
            self.pagar(self.b, grupo)
        self.assertEqual(Pago.objects.filter(grupo=grupo).count(), 1)
        self.assertEqual(hecho[0].organizacion, self.a)

    def test_en_la_misma_es_un_reenvio(self):
        grupo = uuid.uuid4()
        primero = self.pagar(self.a, grupo)
        self.assertEqual(self.pagar(self.a, grupo), primero)
        self.assertEqual(Pago.objects.filter(grupo=grupo).count(), 1)


class CapturaTests(Base):
    def test_un_tipo_de_cambio_en_cero_se_rechaza_no_se_vuelve_uno(self):
        with self.assertRaises(ValidationError) as caso:
            servicios.registrar_cobro(self.cliente, D("10"), anticipo=True, forma_pago="03", usuario=self.gerente,
                                      moneda="USD", tipo_cambio=D("0"))  # fmt: skip
        self.assertIn("tipo_cambio", caso.exception.message_dict)
        with self.assertRaises(ValidationError) as caso:
            servicios.registrar_devolucion(self.cliente, D("10"), forma_pago="03", tipo_cambio=D("0"))
        self.assertIn("tipo_cambio", caso.exception.message_dict)

    def test_la_devolucion_sin_tipo_de_cambio_tambien_revisa_forma_y_moneda(self):
        servicios.registrar_cobro(self.cliente, D("10"), anticipo=True, forma_pago="03", usuario=self.gerente)
        with self.assertRaises(ValidationError) as caso:
            servicios.registrar_devolucion(self.cliente, D("10"), forma_pago="ZZ")
        self.assertIn("forma_pago", caso.exception.message_dict)
        with self.assertRaises(ValidationError) as caso:
            servicios.registrar_devolucion(self.cliente, D("10"), forma_pago="03", moneda="ZZZ")
        self.assertIn("moneda", caso.exception.message_dict)
        self.assertEqual(servicios.registrar_devolucion(self.cliente, D("10"), forma_pago="03")[0].monto, D("-10.00"))

    def test_una_fuente_con_exigible_solo_en_python_no_se_cuenta_en_sql(self):
        fuente = next(f for f in fuentes.fuentes("cobro") if f.exigible is not None)
        self.assertTrue(fuente.en_sql)
        self.assertFalse(replace(fuente, exigible_sql=None).en_sql)


@skipUnless(connections["default"].vendor == "postgresql", "Sin candados de fila en SQLite: corre en Postgres.")
@override_settings(DJANGOM={})
class CandadoDeLaPersonaTests(TransactionTestCase):
    def test_pagarle_mientras_se_revierte_otro_pago_suyo_no_se_interbloquea(self):
        """El reverso tiene el folio y al confirmar lee la llave foránea de la persona; el pago tiene a la persona y espera el
        folio. Con un candado entero Postgres abortaba uno; hallado por la prueba de carrera del consejo del 2026-11-06."""
        persona = get_user_model().objects.create_user("persona", password="x")
        pago = servicios.registrar_pago_a_persona(persona, "5", forma_pago="03")[0]
        desenlace = []

        def pagar():
            try:
                desenlace.append(servicios.registrar_pago_a_persona(persona, "7", forma_pago="03")[0].monto)
            except Exception as error:  # noqa: BLE001 - la prueba mira qué le pasó al hilo
                desenlace.append(error)
            finally:
                connections.close_all()

        hilo = threading.Thread(target=pagar)
        with transaction.atomic():
            servicios.revertir(pago, "Rebotó")
            hilo.start()
            hilo.join(timeout=1)
            self.assertTrue(hilo.is_alive(), "El pago no esperó el folio que tiene el reverso.")
        hilo.join(timeout=10)
        self.assertEqual(desenlace, [D("7.00")])


class CancelarConNotasTests(Base):
    """El bloqueo 4 del consejo no se da: una venta con notas vigentes no se cancela, así que su total no se abona de más."""

    def test_con_nota_vigente_no_se_cancela_y_sin_ella_el_estado_de_cuenta_cuadra(self):
        venta = self.pedido()
        p = venta.partidas.first()
        nota = notas.emitir(venta, self.gerente, {p.pk: D("1")}, "Se devolvió")
        with self.assertRaises(TransicionInvalida):
            ventas.cancelar(venta, self.gerente, "Ya no")
        notas.cancelar(nota, self.gerente, "Error de captura")
        venta.refresh_from_db()
        ventas.cancelar(venta, self.gerente, "Ya no")
        hoy = timezone.localdate()
        estado = saldos.estado_de_cuenta(self.cliente, SimpleNamespace(desde=hoy, hasta=hoy))
        self.assertEqual(estado.saldo_final, D("0"))
        self.assertEqual(estado.saldo_final, saldos.saldo_al(self.cliente, "cobro", "MXN", hoy))


@override_settings(DJANGOM={**AJUSTES, "VENTAS_ALCANCE_POR_VENDEDOR": True})
class SaldoPorVendedorConsistenteTests(DosOrganizaciones):
    """Consejo del 2026-11-16 sobre 0.13.0: con «solo mis ventas», `saldo_al` y `estado_de_cuenta` restaban de las ventas
    propias los cobros de ventas ajenas (y los listaban), mientras `saldo_de_contacto` no: dos cifras en la misma
    pantalla. Ahora los pagos de un documento que el usuario no ve no cuentan en ninguna de las tres."""

    def cifras(self, usuario):
        hoy = timezone.localdate()
        cuenta = saldos.estado_de_cuenta(self.cliente, SimpleNamespace(desde=hoy, hasta=hoy), usuario=usuario)
        return (
            cuenta.saldo_final,
            saldos.saldo_al(self.cliente, "cobro", "MXN", hoy, usuario=usuario),
            saldos.saldo_de_contacto(self.cliente, usuario=usuario).neto,
            cuenta,
        )

    def test_el_cobro_de_una_venta_ajena_no_se_resta_ni_se_lista(self):
        with contexto.usar(organizacion=self.a.pk):
            suya = self.pedido_en(self.a, "2", usuario=self.ambos)
            ajena = self.pedido_en(self.a, "4")
            cobro = self.cobro([(ajena, ajena.total)], f"{ajena.total}")[0]
            final, al, neto, cuenta = self.cifras(self.ambos)
            self.assertEqual((final, al, neto), (suya.total,) * 3)
            self.assertNotIn(cobro.pk, [m.pago.pk for m in cuenta.movimientos if m.pago])
            self.assertEqual(self.cifras(self._jefa())[:3], (suya.total,) * 3)

    def test_un_anticipo_aplicado_a_una_venta_ajena_cuadra(self):
        with contexto.usar(organizacion=self.a.pk):
            suya = self.pedido_en(self.a, "2", usuario=self.ambos)
            ajena = self.pedido_en(self.a, "4")
            anticipo = self.cobro(None, "80", anticipo=True)[0]
            servicios.aplicar_anticipo(anticipo, ajena, D("80"), self._jefa())
            final, al, neto, _ = self.cifras(self.ambos)
            self.assertEqual((final, al, neto), (suya.total,) * 3)


class EstadoDeCuentaSinActivaTests(DosOrganizaciones):
    """Consejo del 2026-11-16 sobre 0.13.0: sin organización activa, `_filas_de_la_vista` solo daba la caja y perdía la
    mitad visible de un anticipo sin organización aplicado a un documento de otra organización, y el estado de cuenta
    dejaba de cuadrar con `saldo_al`."""

    def test_la_mitad_visible_de_una_pareja_partida(self):
        with contexto.usar(organizacion=self.a.pk):
            anticipo = self.cobro(None, "80", anticipo=True)[0]
        QuerySet(Pago).filter(pk=anticipo.pk).update(organizacion=None)  # lo de antes de la primera organización
        anticipo = Pago.objects.get(pk=anticipo.pk)
        de_b = self.pedido_en(self.b, "2")
        with contexto.usar(organizacion=self.b.pk):
            sale, entra = servicios.aplicar_anticipo(anticipo, de_b, D("80"), self._jefa())
        self.assertEqual((sale.organizacion_id, entra.organizacion_id), (None, self.b.pk))
        hoy = timezone.localdate()
        cuenta = saldos.estado_de_cuenta(self.cliente, SimpleNamespace(desde=hoy, hasta=hoy), usuario=self.uno)
        self.assertEqual(cuenta.saldo_final, saldos.saldo_al(self.cliente, "cobro", "MXN", hoy, usuario=self.uno))
        self.assertEqual(cuenta.saldo_final, saldos.saldo_de_contacto(self.cliente, usuario=self.uno).neto)
        self.assertIn(sale.pk, [m.pago.pk for m in cuenta.movimientos if m.pago])


class AcreditacionesSinUsuarioTests(Base):
    """Consejo del 2026-11-16 sobre 0.13.0: una `Fuente.acreditaciones` de un CRM anterior a run-1, sin `usuario=`, se
    llamaba sin filtro y el estado de cuenta volvía a listar las notas de las ventas que el usuario no ve. Ahora falla
    cerrada: el check djangom_pagos.E002 lo avisa al desplegar y el estado de cuenta con usuario no la llama."""

    def setUp(self):
        from djangom.ventas.models import Venta

        original = fuentes.fuente_de(Venta())
        fuentes.registrar_fuente(replace(original, acreditaciones=lambda contacto, moneda, desde, hasta: []))
        self.addCleanup(fuentes.registrar_fuente, original)

    def test_el_check_la_senala(self):
        from djangom.pagos.apps import _revisar_fuentes

        self.assertEqual([e.id for e in _revisar_fuentes()], ["djangom_pagos.E002"])

    def test_con_usuario_no_se_llama_sin_filtro(self):
        from django.core.exceptions import ImproperlyConfigured

        hoy = timezone.localdate()
        periodo = SimpleNamespace(desde=hoy, hasta=hoy)
        with self.assertRaises(ImproperlyConfigured):
            saldos.estado_de_cuenta(self.cliente, periodo, usuario=self.gerente)
        self.assertEqual(saldos.estado_de_cuenta(self.cliente, periodo).movimientos, [])

    def test_la_de_ventas_pasa(self):
        fuentes.registrar_fuente(fuentes.fuente_ventas())
        from djangom.pagos.apps import _revisar_fuentes

        self.assertEqual(_revisar_fuentes(), [])
