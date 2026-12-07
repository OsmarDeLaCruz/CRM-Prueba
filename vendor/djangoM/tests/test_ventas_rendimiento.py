"""djangom.ventas con volumen: el correo con el PDF sin la venta bloqueada, las partidas guardadas en lote y consultas
que no crecen con las partidas.

Hallazgos de origen: banco de carga 2026-10-31 (3 años de datos, 1 vCPU).
"""

from datetime import timedelta
from unittest import mock

from django.core import mail
from django.db import connection
from django.test import override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from djangom.auditoria import Evento, historial
from djangom.contactos import servicios as contactos
from djangom.ventas import documentos, servicios
from djangom.ventas.models import Estado, PartidaVenta, Venta

from .test_ventas_vistas import datos_captura
from .ventas_base import AJUSTES, FETCH, Base, D, partida

PDF = b"%PDF-1.4 prueba"
CAMPOS = [c for c in servicios.CAMPOS_PARTIDA if c != "venta"]


def consultas(funcion) -> int:
    with CaptureQueriesContext(connection) as capturadas:
        funcion()
    return len(capturadas)


def una_por_una(preparadas):
    """El guardado de antes del banco de carga: save() por partida."""
    for p in preparadas:
        p.save()


class CorreoSinCandadoTest(Base):
    def test_pdf_y_smtp_antes_del_candado(self):
        """Banco de carga 2026-10-31: enviar_por_correo bloqueaba la venta (select_for_update) y con el candado
        generaba el PDF con WeasyPrint y llamaba a correo.send(). Ahora el orden es PDF, SMTP y solo al final el
        candado para la transición; la bitácora y el estado quedan como antes."""
        v = self.venta()
        pasos = []
        bloquear = servicios._bloquear
        enviar = mail.EmailMessage.send

        def pdf(venta):
            pasos.append("pdf")
            return PDF

        def send(correo, *args, **kwargs):
            pasos.append("smtp")
            return enviar(correo, *args, **kwargs)

        def candado(venta):
            pasos.append("candado")
            return bloquear(venta)

        with (
            mock.patch.object(documentos, "pdf_de", side_effect=pdf),
            mock.patch.object(mail.EmailMessage, "send", send),
            mock.patch.object(servicios, "_bloquear", side_effect=candado),
        ):
            documentos.enviar_por_correo(v, self.vendedor, "compras@ejemplo.test", "Cotización", "Va")
        self.assertEqual(pasos[:3], ["pdf", "smtp", "candado"])
        v.refresh_from_db()
        self.assertEqual((v.estado, v.datos_cliente["rfc"]), (Estado.ENVIADA, "EJE010101AB1"))
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(historial(v).filter(evento=Evento.NOTA, nota__contains="compras@ejemplo.test").count(), 1)
        self.assertEqual(historial(v).filter(evento=Evento.ESTADO).count(), 1)

    def cambiar_durante_el_smtp(self, v):
        """Simula otra pestaña que guarda el borrador mientras sale el correo."""
        enviar = mail.EmailMessage.send

        def send(correo, *args, **kwargs):
            Venta.objects.filter(pk=v.pk).update(actualizado=timezone.now() + timedelta(seconds=1))
            return enviar(correo, *args, **kwargs)

        return mock.patch.object(mail.EmailMessage, "send", send)

    def test_si_cambio_mientras_se_mandaba_no_queda_enviada(self):
        """Banco de carga 2026-10-31: sin candado durante el SMTP, otra pestaña puede guardar el borrador. Entonces
        no se congela lo que el cliente no recibió: sigue en borrador, la nota del correo que salió se queda y
        (consejo 2026-10-31) no se lanza, para que una transacción de fuera no revierta la nota."""
        v = self.venta()
        with mock.patch.object(documentos, "pdf_de", return_value=PDF), self.cambiar_durante_el_smtp(v):
            enviados = documentos.enviar_por_correo(v, self.vendedor, "compras@ejemplo.test", "Cotización", "Va")
        self.assertEqual(enviados, ["compras@ejemplo.test"])
        v.refresh_from_db()
        self.assertEqual(v.estado, Estado.BORRADOR)
        self.assertTrue(historial(v).filter(evento=Evento.NOTA).exists())  # el correo salió: queda anotado

    def test_por_la_accion_la_nota_del_correo_se_queda(self):
        """Consejo 2026-10-31: la acción ventas.enviar_correo corre en el transaction.atomic del ejecutor; lanzar
        TransicionInvalida tras el SMTP revertía la nota del correo que sí salió. Ahora la salida avisa."""
        from djangom import acciones

        v = self.venta()
        with mock.patch.object(documentos, "pdf_de", return_value=PDF), self.cambiar_durante_el_smtp(v):
            hecho = acciones.ejecutar("ventas.enviar_correo", self.vendedor, {"id": v.pk, "para": "a@cliente.test"})
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(hecho.valor["congelada"], False)
        self.assertIn("vuelve a enviarla", hecho.valor["aviso"])
        v.refresh_from_db()
        self.assertEqual(v.estado, Estado.BORRADOR)
        self.assertTrue(historial(v).filter(evento=Evento.NOTA).exists())

    def test_la_pantalla_muestra_el_aviso_y_no_el_exito(self):
        """Consejo 2026-10-31: si no quedó enviada, la pantalla no dice «Se envió a…»; pide volver a enviarla."""
        v = self.venta()
        self.client.force_login(self.vendedor)
        datos = {"para": "a@cliente.test", "asunto": "Cotización", "mensaje": "Va", "copia": ""}
        with mock.patch.object(documentos, "pdf_de", return_value=PDF), self.cambiar_durante_el_smtp(v):
            r = self.client.post(reverse("djangom_ventas:correo", args=[v.pk]), datos, **FETCH)
        self.assertEqual(r.status_code, 400)
        self.assertIn("vuelve a enviarla", r.content.decode())
        self.assertNotIn("Se envió a", r.content.decode())
        self.assertTrue(historial(v).filter(evento=Evento.NOTA).exists())

    def test_cancelada_mientras_salia_el_pdf_no_se_manda(self):
        """Consejo (2026-10-31): sin el candado durante el PDF, una cancelación en ese lapso mandaba la cotización
        cancelada al cliente. Se relee el estado justo antes del SMTP."""
        v = self.venta()

        def pdf(venta):
            Venta.objects.filter(pk=v.pk).update(estado=Estado.CANCELADA)
            return PDF

        with (
            mock.patch.object(documentos, "pdf_de", side_effect=pdf),
            self.assertRaisesMessage(servicios.TransicionInvalida, "cancelada"),
        ):
            documentos.enviar_por_correo(v, self.vendedor, "compras@ejemplo.test", "Cotización", "Va")
        self.assertEqual(len(mail.outbox), 0)

    def test_borrador_reabierto_sale_con_los_datos_del_cliente_de_hoy(self):
        """Consejo 2026-10-31: con el PDF antes de servicios.enviar, un borrador reabierto salía con el RFC congelado
        del envío anterior aunque el cliente lo hubiera cambiado."""
        from djangom.contactos.models import Contacto

        v = servicios.reabrir(servicios.enviar(self.venta(), self.vendedor), self.vendedor)
        self.assertEqual(v.datos_cliente["rfc"], "EJE010101AB1")
        Contacto.objects.filter(pk=self.cliente.pk).update(rfc="NUE990101XY2")
        vistos = []

        def pdf(venta):
            vistos.append(documentos.html_de(venta))
            return PDF

        with mock.patch.object(documentos, "pdf_de", side_effect=pdf):
            documentos.enviar_por_correo(v, self.vendedor, "compras@ejemplo.test", "Cotización", "Va")
        self.assertIn("NUE990101XY2", vistos[0])
        self.assertNotIn("EJE010101AB1", vistos[0])

    def test_un_pedido_no_se_bloquea(self):
        """Banco de carga 2026-10-31: reenviar un pedido no toma el candado de la venta."""
        v = self.pedido()
        with (
            mock.patch.object(documentos, "pdf_de", return_value=PDF),
            mock.patch.object(servicios, "_bloquear", side_effect=AssertionError("candado")),
        ):
            documentos.enviar_por_correo(v, self.vendedor, "compras@ejemplo.test", "Pedido", "Va")
        self.assertEqual(len(mail.outbox), 1)


class PartidasEnLoteTest(Base):
    def partidas(self, n, cantidad="2"):
        productos = [self.tornillo, self.libro, self.consulta_medica, self.asesoria]
        lista = [partida(productos[i % 4], cantidad, descuento_porcentaje=D(i % 3)) for i in range(n)]
        lista.append(partida(None, "1", "15.5", descripcion="Flete", fiscal={"iva": "16"}))
        return lista

    def foto(self, venta):
        return [tuple(getattr(p, c) for c in CAMPOS) for p in venta.partidas.order_by("orden")]

    def editar(self, venta):
        """Cambia la cantidad de la primera, quita la segunda y agrega una al final."""
        actuales = [servicios._datos_de(p) for p in venta.partidas.select_related("producto")]
        actuales[0].cantidad = D("7")
        return servicios.guardar_borrador(venta, self.vendedor, {}, [actuales[0], *actuales[2:], partida(self.libro)])

    def test_el_lote_deja_las_partidas_identicas(self):
        """Banco de carga 2026-10-31: guardar_borrador hacía save() por partida con la venta bloqueada. En lote
        (bulk_create y bulk_update) quedan los mismos campos: montos, orden, origen del precio y copia del producto."""
        en_lote = self.venta(self.partidas(5))
        with mock.patch.object(servicios, "_guardar_partidas", side_effect=una_por_una):
            antes = self.venta(self.partidas(5))
        self.assertEqual(self.foto(en_lote), self.foto(antes))
        self.assertEqual((en_lote.total, en_lote.traslados), (antes.total, antes.traslados))
        en_lote = self.editar(en_lote)
        with mock.patch.object(servicios, "_guardar_partidas", side_effect=una_por_una):
            antes = self.editar(antes)
        self.assertEqual(self.foto(en_lote), self.foto(antes))
        self.assertEqual([p.orden for p in en_lote.partidas.all()], list(range(1, 7)))
        self.assertEqual(PartidaVenta.objects.filter(venta=en_lote).count(), 6)

    def test_guardar_no_crece_con_las_partidas(self):
        """Banco de carga 2026-10-31: alta y edición del borrador con N partidas cuestan lo mismo que con 3N (los
        precios del catálogo van juntos por cantidad, no uno por partida)."""
        self.venta(self.partidas(1))  # la primera llena las memorias de ContentType y de la serie
        alta = [consultas(lambda n=n: self.venta(self.partidas(n))) for n in (4, 12)]
        self.assertEqual(alta[0], alta[1])
        ventas = [self.venta(self.partidas(n)) for n in (4, 12)]
        edicion = [consultas(lambda v=v: self.editar(v)) for v in ventas]
        self.assertEqual(edicion[0], edicion[1])

    def test_duplicar_no_crece_con_las_partidas(self):
        """Banco de carga 2026-10-31: duplicar pedía precio_con_origen por partida (y otra vez al preparar)."""
        servicios.duplicar(self.venta(self.partidas(1)), self.vendedor)
        ventas = [self.venta(self.partidas(n)) for n in (4, 12)]
        costo = [consultas(lambda v=v: servicios.duplicar(v, self.vendedor)) for v in ventas]
        self.assertEqual(costo[0], costo[1])
        copia = servicios.duplicar(ventas[1], self.vendedor)
        campos = ("orden", "producto_id", "cantidad", "precio_unitario", "origen_precio", "total")
        self.assertEqual(list(copia.partidas.values_list(*campos)), list(ventas[1].partidas.values_list(*campos)))


class ClienteConAutocompletarTest(Base):
    """Banco de carga 2026-10-31: la captura pintaba un <select> con todos los clientes (20 mil: 1.1 MB y ~600 ms en
    local, p50 23 s en el VPS). Ahora el cliente va con el autocompletar de contactos, como el proveedor en compras:
    la página solo trae al elegido y el servidor valida igual que antes."""

    def setUp(self):
        self.client.force_login(self.vendedor)

    def test_la_captura_no_pinta_los_demas_clientes(self):
        for i in range(5):
            contactos.crear(self.gerente, {"tipo": "persona", "nombre": f"Cliente de relleno {i}"})
        html = self.client.get(reverse("djangom_ventas:nueva") + f"?cliente={self.cliente.pk}").content.decode()
        self.assertIn("data-dm-autocompletar=", html)
        self.assertIn("tipo=cliente", html)
        self.assertIn('value="Ejemplo Industrial"', html)
        self.assertIn(f'name="cliente" id="id_cliente_valor" value="{self.cliente.pk}"', html)
        self.assertNotIn("Cliente de relleno", html)

    def test_editar_trae_el_nombre_del_cliente_de_la_venta(self):
        v = self.venta()
        html = self.client.get(reverse("djangom_ventas:editar", args=[v.pk])).content.decode()
        self.assertIn('value="Ejemplo Industrial"', html)
        self.assertIn(f'value="{self.cliente.pk}" data-dm-inicial="{self.cliente.pk}"', html)

    def test_rechaza_un_cliente_que_no_ve_o_que_no_existe(self):
        renglones = [{"producto": self.libro.pk, "cantidad": "1"}]
        with override_settings(DJANGOM={**AJUSTES, "CONTACTOS_ALCANCE_POR_RESPONSABLE": True}):
            r = self.client.post(reverse("djangom_ventas:nueva"), datos_captura(self.cliente, renglones))
        self.assertEqual(r.status_code, 422)
        datos = datos_captura(self.cliente, renglones)
        datos["cliente"] = "987654"
        self.assertEqual(self.client.post(reverse("djangom_ventas:nueva"), datos).status_code, 422)
        self.assertFalse(Venta.objects.exists())
        r = self.client.post(reverse("djangom_ventas:nueva"), datos_captura(self.cliente, renglones))
        self.assertEqual(r.status_code, 302)
        self.assertEqual(Venta.objects.get().cliente, self.cliente)
