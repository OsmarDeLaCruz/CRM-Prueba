"""djangom.organizacion. Origen: coebsa (RazonSocial, empresa activa, serie por razón social) y cimejal (alcance por
organización, contención). Lo que importa: con cero o una nada cambia; con dos, lo ajeno da 404 y el dinero no se cruza."""

import os
import subprocess
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path
from unittest import mock

from django.core.exceptions import ValidationError
from django.template import Context, Template
from django.test import RequestFactory, SimpleTestCase, override_settings
from django.urls import reverse

from djangom import contexto, permisos
from djangom.compras import facturas
from djangom.compras import servicios as compras
from djangom.compras.models import FacturaProveedor, OrdenCompra
from djangom.documentos.pdf import emisor
from djangom.folios.models import Serie
from djangom.organizacion import de_organizacion, emisor_de, opciones_de, para_alta, verificacion
from djangom.organizacion.activa import SESION, de_sesion
from djangom.organizacion.models import Organizacion
from djangom.pagos import saldos
from djangom.pagos import servicios as pagos
from djangom.pagos.models import Direccion, Pago
from djangom.ventas import servicios as ventas
from djangom.ventas.models import Venta

from .organizacion_base import ACTIVA, AJUSTES, DosOrganizaciones, SinOrganizaciones, organizacion, partida

D = Decimal
EMISOR = {
    **AJUSTES,
    "DOCUMENTOS_EMISOR": {"nombre": "Global"},
    "DOCUMENTOS_EMISOR_DE": "djangom.organizacion.emisor_de",
}


class ModeloTests(SinOrganizaciones):
    def _invalida(self, campo, **datos):
        with self.assertRaises(ValidationError) as error:
            Organizacion(nombre="X", **datos).full_clean()
        self.assertIn(campo, error.exception.message_dict)

    def test_valida_con_sat(self):
        self._invalida("rfc", rfc="NOESRFC")
        self._invalida("cp", cp="123")
        self._invalida("regimen", regimen="999")
        # 605 es de persona física; el RFC de 12 es de moral.
        self._invalida("regimen", rfc="ALF010101AB1", regimen="605")

    def test_valida_lo_demas(self):
        self._invalida("prefijo_folios", prefijo_folios="A1")
        self._invalida("color", color="azul")
        self._invalida("logo", logo="https://ejemplo.test/logo.png")
        Organizacion(
            nombre="X", rfc="alf-010101 ab1", prefijo_folios="alf", logo="data:image/png;base64,AAAA"
        ).full_clean()

    def test_normaliza(self):
        o = Organizacion(nombre="X", rfc="alf-010101 ab1", prefijo_folios="alf")
        o.full_clean()
        self.assertEqual((o.rfc, o.prefijo_folios), ("ALF010101AB1", "ALF"))

    def test_prefijo_unico_solo_si_hay(self):
        organizacion("A"), organizacion("B")  # dos sin prefijo no chocan
        organizacion("C", prefijo_folios="CCC")
        with self.assertRaises(ValidationError):
            Organizacion(nombre="D", prefijo_folios="CCC").full_clean()


class CeroYUnaTests(SinOrganizaciones):
    """El criterio clave. Lo demás lo prueban las suites de ventas, compras y pagos, que corren sin organizaciones."""

    def test_sin_organizaciones_todo_queda_sin_organizacion(self):
        venta = self.pedido_en(None, usuario=self.vendedor)
        self.assertIsNone(venta.organizacion_id)
        pago = self.cobro([(venta, None)], usuario=self.vendedor)[0]
        self.assertIsNone(pago.organizacion_id)
        self.assertEqual(venta.folio, "COT-00001")
        self.assertEqual(de_sesion(self.uno, {}), None)
        self.assertEqual(opciones_de(self.uno), [])

    def test_una_sola_no_pide_membresia_ni_filtra(self):
        vieja = self.pedido_en(None)
        unica = organizacion("Unica")
        self.assertEqual(de_sesion(self.ajeno, {}), None)
        self.assertEqual(opciones_de(self.ajeno), [unica])
        nueva = ventas.guardar_borrador(None, self.ajeno, {"cliente": self.cliente}, [partida(self.libro, "1")])
        self.assertEqual(nueva.organizacion, unica)
        self.assertCountEqual(permisos.visibles(self.ajeno, Venta), [vieja, nueva])

    def test_una_sola_con_otra_desactivada_no_oculta_ni_cambia(self):
        vieja = organizacion("Vieja", activo=False)
        unica = organizacion("Unica")
        de_la_vieja = self.pedido_en(vieja)
        self.assertEqual(de_sesion(self.ajeno, {}), None)
        self.assertEqual(para_alta(self.ajeno), unica)
        # Sin activa no se filtra, pero una inactiva no es «la única»: su documento sigue siendo de sus miembros.
        self.assertEqual(list(de_organizacion(Venta.objects.all())), [de_la_vieja])
        self.assertNotIn(de_la_vieja, permisos.visibles(self.ajeno, Venta))

    def test_el_selector_no_se_pinta_con_una(self):
        organizacion("Unica")
        request = RequestFactory().get("/")
        request.user = self.ajeno
        html = Template("{% load djangom_organizacion %}{% selector_organizacion %}").render(
            Context({"request": request})
        )
        self.assertNotIn("<form", html)

    def test_con_una_el_alta_por_la_web_no_cambia_nada(self):
        unica = organizacion("Unica")
        self.client.force_login(self.ajeno)
        with override_settings(**ACTIVA):
            self.assertEqual(self.client.get(reverse("djangom_ventas:listado")).status_code, 200)
        self.assertEqual(ventas.guardar_borrador(None, self.ajeno, {"cliente": self.cliente}, []).organizacion, unica)


class AlcanceTests(DosOrganizaciones):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.venta_a = cls.pedido_en(cls.a)
        cls.venta_b = cls.pedido_en(cls.b)

    def test_cada_quien_ve_lo_suyo(self):
        self.assertEqual(list(permisos.visibles(self.uno, Venta)), [self.venta_a])
        self.assertEqual(list(permisos.visibles(self.dos, Venta)), [self.venta_b])
        self.assertCountEqual(permisos.visibles(self.ambos, Venta), [self.venta_a, self.venta_b])
        self.assertCountEqual(permisos.visibles(self.jefa, Venta), [self.venta_a, self.venta_b])
        self.assertFalse(permisos.visibles(self.ajeno, Venta).exists())

    def test_se_suma_al_alcance_por_vendedor(self):
        propia = ventas.guardar_borrador(None, self.ambos, {"cliente": self.cliente}, [], organizacion=self.a)
        with override_settings(DJANGOM={**AJUSTES, "VENTAS_ALCANCE_POR_VENDEDOR": True}):
            self.assertEqual(list(permisos.visibles(self.ambos, Venta)), [propia])
            self.assertFalse(permisos.visibles(self.dos, Venta).filter(pk=propia.pk).exists())

    def test_lo_ajeno_da_404_en_pantalla(self):
        self.client.force_login(self.uno)
        self.assertEqual(self.client.get(reverse("djangom_ventas:detalle", args=[self.venta_a.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse("djangom_ventas:detalle", args=[self.venta_b.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("djangom_ventas:pdf", args=[self.venta_b.pk])).status_code, 404)
        orden = self.orden_en(self.b)
        self.assertEqual(self.client.get(reverse("djangom_compras:detalle", args=[orden.pk])).status_code, 404)

    def test_el_pago_ajeno_tambien_aunque_el_contacto_sea_compartido(self):
        pago = self.cobro([(self.venta_b, None)])[0]
        self.assertEqual(pago.organizacion, self.b)
        self.assertFalse(permisos.visibles(self.uno, Pago).filter(pk=pago.pk).exists())
        self.assertTrue(permisos.visibles(self.dos, Pago).filter(pk=pago.pk).exists())

    def test_quitar_la_membresia_quita_el_acceso(self):
        self.uno.membresias.all().delete()
        self.assertFalse(permisos.visibles(self.uno, Venta).exists())


class ActivaTests(DosOrganizaciones):
    def test_sin_activa_no_filtra_y_con_activa_si_tambien_a_la_administradora(self):
        a, b, sin = self.pedido_en(self.a), self.pedido_en(self.b), self.huerfano()
        self.assertEqual(de_organizacion(Venta.objects.all()).count(), 3)
        with contexto.usar(organizacion=self.a.pk):
            self.assertCountEqual(de_organizacion(permisos.visibles(self.jefa, Venta)), [a, sin])
        self.assertEqual(de_organizacion(Venta.objects.all(), self.b).count(), 2)
        self.assertIn(b, de_organizacion(Venta.objects.all(), self.b.pk))

    def test_un_modelo_sin_el_campo_no_se_toca(self):
        with contexto.usar(organizacion=self.a.pk):
            self.assertEqual(de_organizacion(Serie.objects.all()).count(), Serie.objects.count())

    def test_alta(self):
        with contexto.usar(organizacion=self.b.pk):
            self.assertEqual(para_alta(self.ambos), self.b)
            with self.assertRaisesMessage(ValidationError, "No perteneces"):
                para_alta(self.uno)
        self.assertEqual(para_alta(self.uno), self.a)  # solo tiene una
        with self.assertRaisesMessage(ValidationError, "Elige"):
            para_alta(self.ambos)
        with self.assertRaisesMessage(ValidationError, "Elige"):
            para_alta(self.ajeno)
        self.assertIsNone(para_alta(self.ambos, exigir=False))

    def test_alta_de_un_proceso_sin_usuario_toma_lo_que_le_fijan(self):
        with contexto.usar(organizacion=self.b.pk):
            self.assertEqual(para_alta(None), self.b)

    def test_una_elegida_que_ya_no_vale_vuelve_a_todas(self):
        sesion = {SESION: self.b.pk}
        self.assertEqual(de_sesion(self.ambos, sesion), self.b.pk)
        Organizacion.objects.filter(pk=self.b.pk).update(activo=False)
        self.assertIsNone(de_sesion(self.ambos, sesion))  # una sola activa: nada que filtrar
        Organizacion.objects.filter(pk=self.b.pk).update(activo=True)
        sesion = {SESION: self.a.pk}
        self.ambos.membresias.filter(organizacion=self.a).delete()
        self.assertEqual(de_sesion(self.ambos, sesion), self.b.pk)  # le queda una
        self.assertEqual(de_sesion(self.jefa, {SESION: 999}), None)

    def test_sesion_selector_y_listas_por_la_web(self):
        a, b = self.pedido_en(self.a), self.pedido_en(self.b)
        self.client.force_login(self.ambos)
        url = reverse("djangom_ventas:listado")
        with override_settings(**ACTIVA):
            self.assertEqual(len(self.client.get(url).context["ventas"]), 2)
            self.assertEqual(
                self.client.post(
                    reverse("djangom_organizacion:elegir"), {"organizacion": b.organizacion_id}
                ).status_code,
                302,
            )
            self.assertEqual([v.pk for v in self.client.get(url).context["ventas"]], [b.pk])
            nueva = self.client.post(reverse("djangom_organizacion:elegir"), {"organizacion": ""})
            self.assertEqual(nueva.status_code, 302)
            self.assertEqual(len(self.client.get(url).context["ventas"]), 2)
            self.client.force_login(self.uno)
            ajena = self.client.post(reverse("djangom_organizacion:elegir"), {"organizacion": self.b.pk})
            self.assertEqual(ajena.status_code, 404)
            self.assertEqual([v.pk for v in self.client.get(url).context["ventas"]], [a.pk])

    def test_el_selector_se_pinta_con_dos(self):
        request = RequestFactory().get("/ventas/?q=x")
        request.user = self.ambos
        self.client.force_login(self.ambos)
        html = Template("{% load djangom_organizacion %}{% selector_organizacion %}").render(
            Context({"request": request})
        )
        for texto in ("Alfa", "Beta", "Todas", 'value="/ventas/?q=x"'):
            self.assertIn(texto, html)


class DineroTests(DosOrganizaciones):
    def test_un_cobro_no_reparte_entre_organizaciones(self):
        a, b = self.pedido_en(self.a), self.pedido_en(self.b)
        with self.assertRaisesMessage(ValidationError, "distintas organizaciones"):
            self.cobro([(a, None), (b, None)], monto="200")
        self.assertFalse(Pago.objects.exists())
        with self.assertRaisesMessage(ValidationError, "distintas organizaciones"):
            pagos.repartir(self.cliente, D("200"), documentos=[(a, None), (b, None)])

    def test_el_cobro_lleva_la_organizacion_del_documento_no_la_activa(self):
        b = self.pedido_en(self.b)
        with contexto.usar(organizacion=self.a.pk):
            filas = self.cobro([(b, None)], usuario=self.ambos)
        self.assertEqual(filas[0].organizacion, self.b)

    def test_lo_sin_organizacion_no_choca(self):
        sin, a = self.huerfano(), self.pedido_en(self.a)
        filas = self.cobro([(sin, None), (a, None)], monto="200")
        self.assertEqual({f.venta_id: f.organizacion_id for f in filas}, {sin.pk: None, a.pk: self.a.pk})

    def test_saldos_y_bandeja_por_activa(self):
        self.pedido_en(self.a, "2")  # $100
        self.pedido_en(self.b, "3")  # $150
        self.assertEqual(saldos.saldo_de_contacto(self.cliente).por_cobrar, D("250"))
        with contexto.usar(organizacion=self.a.pk):
            self.assertEqual(saldos.saldo_de_contacto(self.cliente).por_cobrar, D("100"))
            self.assertEqual(saldos.Pendientes(Direccion.COBRO).count(), 1)
            self.assertEqual(len(saldos.pendientes(Direccion.COBRO)), 1)
        with contexto.usar(organizacion=self.b.pk):
            self.assertEqual(saldos.saldo_de_contacto(self.cliente).por_cobrar, D("150"))

    def test_reparto_automatico_se_queda_en_la_activa(self):
        a = self.pedido_en(self.a, "2")
        self.pedido_en(self.b, "2")
        with contexto.usar(organizacion=self.a.pk):
            reparto = pagos.repartir(self.cliente, D("100"))
        self.assertEqual([f.documento for f in reparto.filas], [a])
        with self.assertRaisesMessage(ValidationError, "distintas organizaciones"):
            pagos.repartir(self.cliente, D("200"))

    def test_anticipo_lleva_la_activa_y_no_se_aplica_a_otra(self):
        with self.assertRaisesMessage(ValidationError, "Elige"):
            self.cobro([], anticipo=True, usuario=self.ambos)
        with contexto.usar(organizacion=self.a.pk):
            anticipo = self.cobro([], anticipo=True, usuario=self.ambos)[0]
            self.assertEqual(anticipo.organizacion, self.a)
            self.assertEqual(saldos.saldo_de_contacto(self.cliente).a_favor, D("100"))
        with contexto.usar(organizacion=self.b.pk):
            self.assertEqual(saldos.saldo_de_contacto(self.cliente).a_favor, D("0"))
            self.assertEqual(saldos.anticipos_con_disponible(self.cliente, Direccion.COBRO), [])
        ajena, propia = self.pedido_en(self.b), self.pedido_en(self.a)
        with self.assertRaisesMessage(ValidationError, "distintas organizaciones"):
            pagos.aplicar_anticipo(anticipo, ajena, D("50"), self.jefa)
        filas = pagos.aplicar_anticipo(anticipo, propia, D("50"), self.jefa)
        self.assertEqual({f.organizacion_id for f in filas}, {self.a.pk})

    def test_reverso_y_devolucion_conservan_la_organizacion(self):
        a = self.pedido_en(self.a)
        fila = self.cobro([(a, None)])[0]
        reverso = pagos.revertir(fila, "error", self.jefa)[0]
        self.assertEqual(reverso.organizacion, self.a)
        self.assertTrue(reverso.folio.startswith("ALF-REC-"))
        with contexto.usar(organizacion=self.a.pk):
            anticipo = self.cobro([], anticipo=True, usuario=self.ambos)[0]
        devuelta = pagos.registrar_devolucion(self.cliente, D("30"), forma_pago="03", usuario=self.jefa)[0]
        self.assertEqual((devuelta.organizacion, devuelta.anticipo), (self.a, anticipo))

    def test_devolucion_no_cruza_organizaciones(self):
        with contexto.usar(organizacion=self.a.pk):
            self.cobro([], monto="10", anticipo=True, usuario=self.ambos)
        with contexto.usar(organizacion=self.b.pk):
            self.cobro([], monto="10", anticipo=True, usuario=self.ambos)
        with self.assertRaisesMessage(ValidationError, "distintas organizaciones"):
            pagos.registrar_devolucion(self.cliente, D("15"), forma_pago="03", usuario=self.jefa)
        self.assertEqual(Pago.objects.filter(tipo="devolucion").count(), 0)

    def test_estado_de_cuenta_por_activa(self):
        a, b = self.pedido_en(self.a), self.pedido_en(self.b)
        self.cobro([(a, None)]), self.cobro([(b, None)])
        with contexto.usar(organizacion=self.a.pk):
            hoy = a.fecha
            periodo = mock.Mock(desde=hoy, hasta=hoy)
            estado = saldos.estado_de_cuenta(self.cliente, periodo)
        self.assertEqual(estado.abonos, D("100"))
        self.assertEqual(estado.cargos, D("100"))


class ComprasTests(DosOrganizaciones):
    def _factura(self, usuario, ordenes=(), **datos):
        base = {"proveedor": self.proveedora, "folio": "F1", "fecha": date(2026, 1, 10), "subtotal": D("100"),
                "traslados": D("16"), "vencimiento": date(2026, 2, 10), "total": D("116"), "moneda": "MXN", **datos}  # fmt: skip
        return facturas.registrar_factura(usuario, base, ordenes=ordenes)

    def enviada(self, org):
        return compras.enviar(self.orden_en(org), self.jefa)

    def test_orden_y_factura_llevan_la_suya(self):
        orden = self.orden_en(None, usuario=self.uno)
        self.assertEqual(orden.organizacion, self.a)
        self.assertEqual(self._factura(self.dos).organizacion, self.b)

    def test_factura_de_ordenes_de_dos_organizaciones(self):
        with self.assertRaisesMessage(ValidationError, "distintas organizaciones"):
            self._factura(self.jefa, [self.enviada(self.a), self.enviada(self.b)])
        self.assertEqual(self._factura(self.jefa, [self.enviada(self.b)]).organizacion, self.b)

    def test_la_factura_sin_orden_con_varias_pide_elegir(self):
        with self.assertRaisesMessage(ValidationError, "Elige"):
            self._factura(self.ambos)

    def test_filtran_y_404(self):
        orden_a, orden_b = self.enviada(self.a), self.enviada(self.b)
        factura_b = self._factura(self.jefa, [orden_b])
        self.assertEqual(list(permisos.visibles(self.uno, OrdenCompra)), [orden_a])
        self.assertFalse(permisos.visibles(self.uno, FacturaProveedor).exists())
        self.client.force_login(self.uno)
        url = reverse("djangom_compras:factura", args=[factura_b.pk])
        self.assertEqual(self.client.get(url).status_code, 404)
        with contexto.usar(organizacion=self.a.pk):
            self.assertEqual(list(facturas.ordenes_abiertas_de(self.proveedora)), [orden_a])

    def test_el_saldo_por_pagar_es_de_la_activa(self):
        self._factura(self.jefa, [self.enviada(self.b)])
        with contexto.usar(organizacion=self.a.pk):
            self.assertEqual(saldos.saldo_de_contacto(self.proveedora, Direccion.PAGO).por_cobrar, D("0"))
        with contexto.usar(organizacion=self.b.pk):
            self.assertEqual(saldos.saldo_de_contacto(self.proveedora, Direccion.PAGO).por_cobrar, D("116"))

    def test_rfc_receptor_de_la_organizacion(self):
        self.assertEqual(facturas.rfc_empresa(self.a), "ALF010101AB1")
        self.assertEqual(facturas.rfc_empresa(None), facturas.rfc_empresa())


class FolioYEmisorTests(DosOrganizaciones):
    def test_con_prefijo_serie_propia_y_sin_prefijo_la_de_siempre(self):
        antes = self.huerfano()
        self.assertEqual(antes.folio, "COT-00001")
        alfa, beta = self.pedido_en(self.a), self.pedido_en(self.b)
        self.assertEqual((alfa.folio, alfa.folio_pedido), ("ALF-COT-00001", "ALF-PED-00001"))
        self.assertEqual(beta.folio, "COT-00002")
        self.assertTrue(Serie.objects.filter(clave="cotizaciones-alf").exists())
        self.assertEqual(self.orden_en(self.a).folio, "ALF-OC-00001")
        self.assertEqual(self.cobro([(alfa, None)])[0].folio, "ALF-REC-00001")

    def test_duplicar_conserva_la_organizacion(self):
        venta = self.pedido_en(self.b)
        with contexto.usar(organizacion=self.a.pk):
            copia = ventas.duplicar(venta, self.ambos)
        self.assertEqual(copia.organizacion, self.b)

    def test_emisor(self):
        venta = self.pedido_en(self.a)
        datos = emisor_de(venta)
        self.assertEqual((datos["nombre"], datos["rfc"], datos["cp"]), ("Alfa", "ALF010101AB1", "44100"))
        self.assertIsNone(emisor_de(self.huerfano()))
        with override_settings(DJANGOM=EMISOR):
            self.assertEqual(emisor(documento=venta)["razon_social"], "Alfa SA")
            self.assertEqual(emisor(documento=self.huerfano())["nombre"], "Global")

    def test_emisor_de_lo_que_no_lleva_el_campo(self):
        estado = object()
        self.assertIsNone(emisor_de(estado))
        with contexto.usar(organizacion=self.b.pk):
            self.assertEqual(emisor_de(estado)["nombre"], "Beta")


class VerificacionTests(SimpleTestCase):
    def test_instalada_no_dice_nada(self):
        self.assertEqual(verificacion.falta_la_app(None), [])

    def test_sin_la_app_el_check_lo_dice_con_claridad(self):
        raiz = Path(__file__).resolve().parent.parent
        # Sin DJANGOM_PG: con Postgres, `check` abre la base «hilos», que en las pruebas solo existe con prefijo test_.
        entorno = {k: v for k, v in os.environ.items() if k != "DJANGOM_PG"} | {"PYTHONPATH": str(raiz)}
        resultado = subprocess.run(
            [sys.executable, "-m", "django", "check", "--settings=tests.settings_sin_organizacion"], cwd=raiz,
            capture_output=True, text=True, env=entorno, timeout=120, check=False,
        )  # fmt: skip
        salida = resultado.stderr + resultado.stdout
        self.assertNotEqual(resultado.returncode, 0)
        self.assertIn("djangom_organizacion.E001", salida)
        self.assertIn("exige djangom.organizacion en INSTALLED_APPS", salida)
        self.assertNotIn("Traceback (most recent call", salida.split("SystemCheckError")[0])
