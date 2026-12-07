"""djangom.ventas: PDF de la cotización o del pedido, envío por correo con el PDF adjunto, y el enganche con
djangom.inventario (con un inventario de prueba que cumple el contrato y, si está instalado, con el real).

El PDF con WeasyPrint se salta si no está instalado (extra «pdf»), como tests/test_exportar.py.
"""

import smtplib
from types import SimpleNamespace
from unittest import mock, skipUnless

from django.contrib.auth.models import Group
from django.core import mail
from django.core.exceptions import ValidationError
from django.test import override_settings
from django.urls import reverse

from djangom.auditoria import Evento, historial
from djangom.exportar import DependenciaFaltante, _dependencias
from djangom.ventas import documentos, inventario, servicios
from djangom.ventas.models import Estado

from .ventas_base import AJUSTES, FETCH, Base, D, partida

try:
    _dependencias.weasyprint()
    HAY_WEASYPRINT = True
except DependenciaFaltante:
    HAY_WEASYPRINT = False

EMISOR = {"nombre": "Comercial de Prueba", "rfc": "CPR010101AB1", "regimen": "601", "cp": "44100",
          "direccion": "Calle 1 #2, Guadalajara", "leyenda": "Precios sujetos a cambio sin previo aviso."}  # fmt: skip
PDF_FALSO = b"%PDF-1.4 prueba"


@override_settings(DJANGOM={**AJUSTES, "VENTAS_EMISOR": EMISOR})
class PdfTest(Base):
    def test_el_html_trae_emisor_cliente_partidas_impuestos_y_letra(self):
        v = self.venta([partida(self.tornillo, "2"), partida(self.asesoria)], direccion_entrega=self.direccion)
        html = documentos.html_de(v)
        for texto in ("Comercial de Prueba", "RFC CPR010101AB1", "Cotización", "COT-00001", "EJE010101AB1", "Av. Juárez",
                      "T-1", "IVA 16 %", "Retención de IVA", "Retención de ISR", "$9,765.33",
                      "NUEVE MIL SETECIENTOS SESENTA Y CINCO PESOS 33/100 M.N.", "Precios sujetos a cambio",
                      "--dm-primario"):  # fmt: skip
            with self.subTest(texto=texto):
                self.assertIn(texto, html)
        self.assertNotIn("Cancelada</div>", html)

    def test_pedido_cancelado_lleva_su_folio_y_el_sello(self):
        v = servicios.cancelar(self.pedido(), self.vendedor, "Perdida")
        html = documentos.html_de(v)
        self.assertIn("PED-00001", html)
        self.assertIn("dm-doc-sello", html)

    def test_sin_red_ni_archivos(self):
        html = documentos.html_de(self.venta())
        self.assertNotIn("http://", html)
        self.assertNotIn("<link", html)

    @skipUnless(HAY_WEASYPRINT, "WeasyPrint no está instalado (extra «pdf»)")
    def test_el_pdf_con_weasyprint(self):
        contenido = documentos.pdf_de(self.venta([partida(self.tornillo, "1000", "0.9358")]))
        self.assertTrue(contenido.startswith(b"%PDF"))

    def test_la_vista_del_pdf(self):
        v = self.venta()
        self.client.force_login(self.consulta)
        r = self.client.get(reverse("djangom_ventas:pdf", args=[v.pk]), {"html": "1"})
        self.assertContains(r, "COT-00001")
        with mock.patch.object(documentos, "pdf_de", return_value=PDF_FALSO):
            r = self.client.get(reverse("djangom_ventas:pdf", args=[v.pk]), {"descargar": "1"})
        self.assertEqual((r["Content-Type"], r.content), ("application/pdf", PDF_FALSO))
        self.assertIn("attachment", r["Content-Disposition"])
        self.assertIn("Cotizaci%C3%B3n%20COT-00001.pdf", r["Content-Disposition"])
        with mock.patch.object(documentos, "pdf_de", side_effect=DependenciaFaltante("Falta WeasyPrint")):
            r = self.client.get(reverse("djangom_ventas:pdf", args=[v.pk]), **FETCH)
        self.assertEqual((r.status_code, r.json()["error"]), (400, "Falta WeasyPrint"))


@override_settings(DJANGOM={**AJUSTES, "VENTAS_EMISOR": EMISOR}, DEFAULT_FROM_EMAIL="ventas@prueba.test")
@mock.patch.object(documentos, "pdf_de", return_value=PDF_FALSO)
class CorreoTest(Base):
    def test_manda_el_pdf_adjunto_y_queda_enviada(self, _pdf):
        v = self.venta()
        enviados = documentos.enviar_por_correo(v, self.vendedor, "compras@ejemplo.test; otro@ejemplo.test", "", "Hola")
        self.assertEqual(enviados, ["compras@ejemplo.test", "otro@ejemplo.test"])
        correo = mail.outbox[0]
        self.assertEqual(
            (correo.subject, correo.from_email, correo.body), ("Cotización COT-00001", "ventas@prueba.test", "Hola")
        )
        self.assertEqual(correo.attachments[0], ("Cotización COT-00001.pdf", PDF_FALSO, "application/pdf"))
        v.refresh_from_db()
        self.assertEqual(v.estado, Estado.ENVIADA)
        self.assertTrue(historial(v).filter(evento=Evento.NOTA, nota__contains="compras@ejemplo.test").exists())

    def test_un_asunto_con_salto_de_linea_no_da_500(self, _pdf):
        """Inspección del 2026-10-17: «Hola\nBcc: x@y.com» pasaba el formulario y EmailMessage lanzaba ValueError."""
        documentos.enviar_por_correo(self.venta(), self.vendedor, "compras@ejemplo.test", "Hola\nBcc: x@y.com", "")
        self.assertEqual(mail.outbox[0].subject, "Hola Bcc: x@y.com")
        self.assertEqual(mail.outbox[0].bcc, [])

    def test_si_el_correo_falla_no_queda_enviada(self, _pdf):
        v = self.venta()
        with mock.patch("django.core.mail.EmailMessage.send", side_effect=smtplib.SMTPException("sin servidor")):
            with self.assertRaises(smtplib.SMTPException):
                documentos.enviar_por_correo(v, self.vendedor, "compras@ejemplo.test", "Asunto", "")
        v.refresh_from_db()
        self.assertEqual(v.estado, Estado.BORRADOR)
        self.assertFalse(historial(v).filter(evento=Evento.NOTA).exists())

    def test_correos_invalidos_vacios_y_cancelada(self, _pdf):
        v = self.venta()
        for para in ("no-es-correo", ""):
            with self.subTest(para=para), self.assertRaises(ValidationError) as error:
                documentos.enviar_por_correo(v, self.vendedor, para, "A", "")
            self.assertIn("para", error.exception.message_dict)
        servicios.cancelar(v, self.vendedor, "Perdida")
        with self.assertRaisesMessage(ValidationError, "cancelada"):
            documentos.enviar_por_correo(v, self.vendedor, "a@b.test", "A", "")
        self.assertEqual(mail.outbox, [])

    def test_por_la_vista(self, _pdf):
        v = self.pedido()
        self.client.force_login(self.vendedor)
        r = self.client.get(reverse("djangom_ventas:detalle", args=[v.pk]))
        self.assertEqual(r.context["form_correo"].initial["para"], "compras@ejemplo.test")
        self.assertIn("el pedido PED-00001 por un total de $232.00", r.context["form_correo"].initial["mensaje"])
        datos = {"para": "compras@ejemplo.test", "asunto": "Su pedido", "mensaje": "Adjunto."}
        r = self.client.post(reverse("djangom_ventas:correo", args=[v.pk]), datos, **FETCH)
        self.assertEqual(r.json()["mensaje"], "Se envió a compras@ejemplo.test.")
        self.assertEqual(mail.outbox[0].attachments[0][0], "Pedido PED-00001.pdf")
        r = self.client.post(reverse("djangom_ventas:correo", args=[v.pk]), {**datos, "para": "x@"}, **FETCH)
        self.assertIn("para", r.json()["errores"])


class InventarioDePrueba:
    """Cumple el contrato de djangom.inventario.servicios y anota cada llamada. Las salidas son Group (un modelo
    cualquiera con pk y _meta.label), para probar que la reversión carga el movimiento guardado."""

    def __init__(self, falla_reservar=False):
        self.llamadas = []
        self.falla_reservar = falla_reservar

    def reservar(self, producto, almacen, cantidad, *, referencia, usuario):
        if self.falla_reservar:
            raise ValueError(f"Sin existencia de {producto.codigo}.")
        self.llamadas.append(("reservar", producto.codigo, cantidad, referencia))

    def liberar(self, referencia):
        self.llamadas.append(("liberar", referencia))

    def salida(self, producto, almacen, cantidad, *, referencia, usuario, motivo):
        self.llamadas.append(("salida", producto.codigo, cantidad, motivo))
        return Group.objects.create(name=f"mov-{len(self.llamadas)}")

    def bloquear_existencias(self, pares):
        pass

    def revertir(self, movimiento, usuario, motivo, *, desde_documento):
        self.llamadas.append(("revertir", movimiento.name, motivo))

    def disponible(self, producto, almacen=None):
        return D("7")


class InventarioTest(Base):
    def enganchar(self, falso):
        for parche in (
            mock.patch.object(inventario, "activo", return_value=True),
            mock.patch.object(inventario, "_servicios", return_value=falso),
            mock.patch.object(inventario, "almacen", return_value=SimpleNamespace(pk=1)),
        ):
            parche.start()
            self.addCleanup(parche.stop)
        return falso

    def test_apagado_no_se_toca(self):
        with override_settings(DJANGOM={**AJUSTES, "VENTAS_INVENTARIO": False}):
            v = self.pedido()
            servicios.registrar_entrega(v, self.vendedor, {v.partidas.get().pk: D("2")})
        self.assertEqual(v.partidas.get().entregas.get().movimiento, {})

    def test_aceptar_reserva_solo_lo_inventariable(self):
        falso = self.enganchar(InventarioDePrueba())
        v = self.pedido([partida(self.tornillo, "3"), partida(self.asesoria)])
        ref = v
        self.assertEqual(falso.llamadas, [("liberar", ref), ("reservar", "T-1", D("3"), ref)])

    def test_entrega_da_salida_y_vuelve_a_reservar_lo_pendiente(self):
        falso = self.enganchar(InventarioDePrueba())
        v = self.pedido([partida(self.tornillo, "5"), partida(self.consulta_medica, "1")])
        t = v.partidas.get(codigo="T-1")
        falso.llamadas.clear()
        e = servicios.registrar_entrega(v, self.vendedor, {t.pk: D("2")})
        ref = v
        self.assertEqual(falso.llamadas, [
            ("salida", "T-1", D("2"), "Entrega 1 de PED-00001"), ("liberar", ref), ("reservar", "T-1", D("3"), ref),
        ])  # fmt: skip
        self.assertEqual(e.partidas.get().movimiento["modelo"], "auth.Group")
        falso.llamadas.clear()
        servicios.revertir_entrega(e, self.vendedor, "Regresó")
        self.assertEqual(falso.llamadas[0], ("revertir", "mov-1", "Regresó"))
        self.assertEqual(falso.llamadas[-1], ("reservar", "T-1", D("5"), ref))

    def test_candados_en_orden_de_producto(self):
        """Revisión de corrección: reservas, salidas y reversos iban en el orden de las partidas; dos ventas con los
        mismos productos en orden inverso se esperaban una a la otra (deadlock en Postgres)."""
        falso = self.enganchar(InventarioDePrueba())
        v = self.pedido([partida(self.libro, "2"), partida(self.tornillo, "3")])
        orden = sorted(["L-1", "T-1"], key=lambda c: {"L-1": self.libro.pk, "T-1": self.tornillo.pk}[c])
        self.assertEqual([x[1] for x in falso.llamadas if x[0] == "reservar"], orden)
        falso.llamadas.clear()
        e = servicios.registrar_entrega(v, self.vendedor, {p.pk: p.cantidad for p in v.partidas.all()})
        self.assertEqual([x[1] for x in falso.llamadas if x[0] == "salida"], orden)
        falso.llamadas.clear()
        servicios.revertir_entrega(e, self.vendedor, "Regresó")
        salidas = {p.partida.codigo: p.movimiento["pk"] for p in e.partidas.select_related("partida")}
        revertidos = [x[1] for x in falso.llamadas if x[0] == "revertir"]
        self.assertEqual(revertidos, [Group.objects.get(pk=salidas[c]).name for c in orden])

    def test_cancelar_libera(self):
        falso = self.enganchar(InventarioDePrueba())
        v = self.pedido()
        falso.llamadas.clear()
        servicios.cancelar(v, self.vendedor, "Ya no")
        self.assertEqual(falso.llamadas, [("liberar", v)])

    def test_el_error_del_inventario_revierte_todo(self):
        self.enganchar(InventarioDePrueba(falla_reservar=True))
        v = self.venta()
        with self.assertRaisesMessage(ValidationError, "Sin existencia de T-1."):
            servicios.aceptar(v, self.vendedor)
        v.refresh_from_db()
        self.assertEqual((v.estado, v.folio_pedido), (Estado.BORRADOR, ""))


@override_settings(DJANGOM={**AJUSTES, "VENTAS_INVENTARIO": True})
class InventarioRealTest(Base):
    """Con djangom.inventario: aceptar aparta, entregar saca (y consume lo apartado), revertir y cancelar devuelven."""

    def setUp(self):
        from djangom.inventario import servicios as inv
        from djangom.inventario.models import Almacen

        self.inv = inv
        almacen = Almacen.objects.create(nombre="Principal", clave="PRI", por_defecto=True)
        inv.entrada(self.tornillo, almacen, D("10"), D("60"), usuario=self.gerente, motivo="Inicial")

    def test_ciclo_con_inventario(self):
        self.assertTrue(inventario.activo())
        v = self.pedido([partida(self.tornillo, "3"), partida(self.asesoria)])
        self.assertEqual(self.inv.disponible(self.tornillo), D("7"))
        e = servicios.registrar_entrega(v, self.vendedor, {v.partidas.get(codigo="T-1").pk: D("2")})
        self.assertEqual((self.inv.existencia(self.tornillo), self.inv.disponible(self.tornillo)), (D("8"), D("7")))
        self.assertTrue(e.partidas.get().movimiento)
        servicios.revertir_entrega(e, self.vendedor, "Prueba")
        self.assertEqual((self.inv.existencia(self.tornillo), self.inv.disponible(self.tornillo)), (D("10"), D("7")))
        servicios.cancelar(v, self.vendedor, "Prueba")
        self.assertEqual(self.inv.disponible(self.tornillo), D("10"))

    def test_entrega_de_otro_almacen_bloquea_las_reservas_antes_del_folio(self):
        """Consejo final 2: con la entrega desde un almacén que no es el por defecto, la salida tomaba el folio y
        después, al volver a apartar lo pendiente, se bloqueaba la existencia del almacén de las reservas (deadlock en
        Postgres contra un movimiento de ese producto)."""
        from djangom.inventario.models import Almacen
        from tests.test_inventario import candados, existencias_antes_del_folio

        principal = Almacen.objects.get(por_defecto=True)
        tienda = Almacen.objects.create(nombre="Tienda", clave="TIE")
        self.inv.entrada(self.tornillo, tienda, D("10"), D("60"), usuario=self.gerente, motivo="Inicial")
        v = self.pedido([partida(self.tornillo, "3")])
        with candados() as pedidos:
            servicios.registrar_entrega(
                v, self.vendedor, {v.partidas.get().pk: D("2")}, almacen_id=tienda.pk
            )  # fmt: skip
        antes = existencias_antes_del_folio(pedidos)
        self.assertIn((self.tornillo.pk, tienda.pk), antes)
        self.assertIn((self.tornillo.pk, principal.pk), antes)

    def test_sin_existencia_no_se_acepta(self):
        v = self.venta([partida(self.tornillo, "11")])
        with self.assertRaises(ValidationError):
            servicios.aceptar(v, self.vendedor)
        v.refresh_from_db()
        self.assertEqual((v.estado, v.folio_pedido), (Estado.BORRADOR, ""))

    def test_entrega_bloquea_todas_las_existencias_antes_del_folio(self):
        """Consejo final 2026-10-16: cada salida bloqueaba su existencia y luego el consecutivo de la serie
        «inventario»; con varias partidas, la entrega esperaba la existencia del siguiente producto teniendo el
        consecutivo, y un movimiento de ese producto cerraba el ciclo (deadlock en Postgres)."""
        from djangom.inventario.models import Almacen

        from .test_inventario import candados, existencias_antes_del_folio

        almacen = Almacen.objects.get(clave="PRI")
        self.inv.entrada(self.libro, almacen, D("10"), D("20"), usuario=self.gerente)
        v = self.pedido([partida(self.libro, "2"), partida(self.tornillo, "3")])
        with candados() as pedidos:
            servicios.registrar_entrega(v, self.vendedor, {p.pk: p.cantidad for p in v.partidas.all()})
        self.assertEqual(
            existencias_antes_del_folio(pedidos), {(self.libro.pk, almacen.pk), (self.tornillo.pk, almacen.pk)}
        )

    def test_la_salida_de_una_entrega_no_se_revierte_desde_inventario(self):
        """Revisión de corrección: la salida de una entrega se revertía desde inventario y la entrega seguía vigente."""
        from djangom.inventario.models import Movimiento

        v = self.pedido([partida(self.tornillo, "3")])
        e = servicios.registrar_entrega(v, self.vendedor, {v.partidas.get().pk: D("2")})
        mov = Movimiento.objects.get(pk=e.partidas.get().movimiento["pk"])
        with self.assertRaisesMessage(ValidationError, "revierte la entrega desde ventas"):
            self.inv.revertir(mov, self.gerente, "Se capturó dos veces")
        self.assertEqual(self.inv.existencia(self.tornillo), D("8"))
        servicios.revertir_entrega(e, self.vendedor, "Regresó")
        self.assertEqual(self.inv.existencia(self.tornillo), D("10"))
