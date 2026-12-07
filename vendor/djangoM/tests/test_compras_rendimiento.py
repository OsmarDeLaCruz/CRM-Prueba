"""djangom.compras con volumen: la suma por moneda de cuentas por pagar y el Excel en SQL, y consultas que no crecen
con las facturas, las partidas o los pagos.

Hallazgos de origen: banco de carga 2026-10-31 (3 años de datos, 1 vCPU).
"""

from datetime import timedelta
from unittest import mock

from django.core import mail
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from djangom.auditoria import Evento, historial
from djangom.compras import documentos, servicios, vistas
from djangom.compras.models import Estado, FacturaProveedor, OrdenCompra
from djangom.compras.vistas_facturas import _sumas

from .compras_base import FETCH, Base, D, partida


def consultas(funcion) -> int:
    with CaptureQueriesContext(connection) as capturadas:
        funcion()
    return len(capturadas)


class SumasDeFacturasTest(Base):
    def factura(self, folio, total, moneda="MXN", pagado=None):
        datos = {"proveedor": self.proveedor, "folio": folio, "fecha": timezone.localdate(), "total": total}
        if moneda != "MXN":
            datos.update(moneda=moneda, tipo_cambio=D("18.5"))
        f = servicios.registrar_factura(self.comprador, datos)
        if pagado:
            servicios.pagar_factura(f, self.tesorero, pagado)
        return f

    def facturas(self, n, desde=0):
        for i in range(desde, desde + n):
            self.factura(f"F-{i}", "100.00", pagado="30.00" if i % 2 else None)

    def test_la_suma_en_sql_es_la_de_antes(self):
        """Banco de carga 2026-10-31: _sumas traía todas las facturas del filtro (list) y un IN con todos sus pagos;
        ahora es un GROUP BY con lo pagado en subconsulta. Mismo total, saldo y conteo por moneda, sin canceladas."""
        self.factura("A", "1160.00", pagado="400.00")
        self.factura("B", "500.00")
        self.factura("C", "250.50", moneda="USD", pagado="250.50")
        self.factura("D", "99.99", moneda="USD", pagado="10.00")
        servicios.cancelar_factura(self.factura("E", "777.00"), self.comprador, "Error de captura")
        qs = FacturaProveedor.objects.all()
        esperado: dict = {}
        for f in vistas.facturas_con_saldo(qs.exclude(estado="cancelada")):
            s = esperado.setdefault(f.moneda, {"moneda": f.moneda, "total": D("0"), "saldo": D("0"), "n": 0})
            s["total"] += f.total
            s["saldo"] += f.saldo
            s["n"] += 1
        self.assertEqual(_sumas(qs), [esperado["MXN"], esperado["USD"]])
        self.assertEqual(
            [(s["moneda"], s["total"], s["saldo"], s["n"]) for s in _sumas(qs)],
            [("MXN", D("1660.00"), D("1260.00"), 2), ("USD", D("350.49"), D("89.99"), 2)],
        )

    def test_el_listado_no_crece_con_las_facturas(self):
        """Banco de carga 2026-10-31: el listado (página, htmx y JSON) cuesta lo mismo con N facturas que con 3N."""
        self.client.force_login(self.gerente)
        url = reverse("djangom_compras:facturas")
        self.facturas(4)
        antes = [consultas(lambda: self.client.get(url)), consultas(lambda: self.client.get(url, **FETCH))]
        self.facturas(8, desde=4)
        despues = [consultas(lambda: self.client.get(url)), consultas(lambda: self.client.get(url, **FETCH))]
        self.assertEqual(antes, despues)
        datos = self.client.get(url, **FETCH).json()
        self.assertEqual(datos["sumas"], [{"moneda": "MXN", "total": "1200.00", "saldo": "1020.00", "facturas": 12}])

    def test_el_excel_trae_lo_pagado_sin_un_in_con_todas(self):
        """Banco de carga 2026-10-31: el Excel de cuentas por pagar anota lo pagado en la base (con 3N facturas, las
        mismas consultas que con N) y da los mismos montos que la página."""
        self.client.force_login(self.gerente)
        url = reverse("djangom_compras:exportar_facturas")
        self.facturas(3)
        antes = consultas(lambda: self.client.get(url))
        self.facturas(6, desde=3)
        self.assertEqual(antes, consultas(lambda: self.client.get(url)))
        qs = FacturaProveedor.objects.order_by("pk")
        anotadas = [(f.pk, f.pagado, f.total - f.pagado) for f in vistas.con_pagado(qs)]
        self.assertEqual(anotadas, [(f.pk, f.pagado, f.saldo) for f in vistas.facturas_con_saldo(qs)])


class CorreoSinCandadoTest(Base):
    def test_pdf_y_smtp_antes_del_candado(self):
        """Banco de carga 2026-10-31: enviar_por_correo bloqueaba la orden y con el candado generaba el PDF y mandaba
        el correo. Ahora el orden es PDF, SMTP y al final el candado para la transición; estado y bitácora igual."""
        orden = self.orden()
        pasos = []
        bloquear, enviar = servicios._bloquear, mail.EmailMessage.send

        def send(correo, *args, **kwargs):
            pasos.append("smtp")
            return enviar(correo, *args, **kwargs)

        with (
            mock.patch.object(documentos, "pdf_de", side_effect=lambda o: pasos.append("pdf") or b"%PDF"),
            mock.patch.object(mail.EmailMessage, "send", send),
            mock.patch.object(servicios, "_bloquear", side_effect=lambda o: pasos.append("candado") or bloquear(o)),
        ):
            documentos.enviar_por_correo(orden, self.comprador, "a@proveedora.test", "Orden", "Va")
        self.assertEqual(pasos[:3], ["pdf", "smtp", "candado"])
        orden.refresh_from_db()
        self.assertEqual((orden.estado, orden.datos_proveedor["rfc"]), (Estado.ENVIADA, "PRV020202CD3"))
        self.assertEqual(historial(orden).filter(evento=Evento.NOTA, nota__contains="a@proveedora.test").count(), 1)

    def cambiar_durante_el_smtp(self, orden):
        """Simula otra pestaña que guarda el borrador mientras sale el correo."""
        enviar = mail.EmailMessage.send

        def send(correo, *args, **kwargs):
            OrdenCompra.objects.filter(pk=orden.pk).update(actualizado=timezone.now() + timedelta(seconds=1))
            return enviar(correo, *args, **kwargs)

        return mock.patch.object(mail.EmailMessage, "send", send)

    def test_si_cambio_mientras_se_mandaba_no_queda_enviada(self):
        """Banco de carga 2026-10-31: si otra pestaña guardó el borrador durante el SMTP, no se congela lo que el
        proveedor no recibió: sigue en borrador, la nota del correo que salió se queda y (consejo 2026-10-31) no se
        lanza, para que una transacción de fuera no revierta la nota."""
        orden = self.orden([partida(self.tornillo, "3")])
        with mock.patch.object(documentos, "pdf_de", return_value=b"%PDF"), self.cambiar_durante_el_smtp(orden):
            documentos.enviar_por_correo(orden, self.comprador, "a@proveedora.test", "Orden", "Va")
        orden.refresh_from_db()
        self.assertEqual(orden.estado, Estado.BORRADOR)
        self.assertTrue(historial(orden).filter(evento=Evento.NOTA).exists())  # el correo salió: queda anotado

    def test_por_la_accion_la_nota_del_correo_se_queda(self):
        """Consejo 2026-10-31: la acción compras.enviar_correo corre en el transaction.atomic del ejecutor; lanzar
        TransicionInvalida tras el SMTP revertía la nota del correo que sí salió. Ahora la salida avisa."""
        from djangom import acciones

        orden = self.orden([partida(self.tornillo, "3")])
        datos = {"id": orden.pk, "para": "a@proveedora.test", "asunto": "Orden", "mensaje": "Va"}
        with mock.patch.object(documentos, "pdf_de", return_value=b"%PDF"), self.cambiar_durante_el_smtp(orden):
            hecho = acciones.ejecutar("compras.enviar_correo", self.comprador, datos)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(hecho.valor["congelada"], False)
        self.assertIn("vuelve a enviarla", hecho.valor["aviso"])
        orden.refresh_from_db()
        self.assertEqual(orden.estado, Estado.BORRADOR)
        self.assertTrue(historial(orden).filter(evento=Evento.NOTA).exists())

    def test_la_pantalla_muestra_el_aviso_y_no_el_exito(self):
        """Consejo 2026-10-31: si no quedó enviada, la pantalla no dice «Se envió a…»; pide volver a enviarla."""
        orden = self.orden([partida(self.tornillo, "3")])
        self.client.force_login(self.comprador)
        datos = {"para": "a@proveedora.test", "asunto": "Orden", "mensaje": "Va", "copia": ""}
        with mock.patch.object(documentos, "pdf_de", return_value=b"%PDF"), self.cambiar_durante_el_smtp(orden):
            r = self.client.post(reverse("djangom_compras:correo", args=[orden.pk]), datos, **FETCH)
        self.assertEqual(r.status_code, 400)
        self.assertIn("vuelve a enviarla", r.content.decode())
        self.assertNotIn("Se envió a", r.content.decode())
        self.assertTrue(historial(orden).filter(evento=Evento.NOTA).exists())

    def test_cancelada_mientras_salia_el_pdf_no_se_manda(self):
        """Consejo (2026-10-31): sin el candado durante el PDF, una cancelación en ese lapso mandaba la orden cancelada
        al proveedor. Se relee el estado justo antes del SMTP."""
        orden = self.orden([partida(self.tornillo, "3")])

        def pdf(o):
            OrdenCompra.objects.filter(pk=orden.pk).update(estado=Estado.CANCELADA)
            return b"%PDF"

        with (
            mock.patch.object(documentos, "pdf_de", side_effect=pdf),
            self.assertRaisesMessage(servicios.TransicionInvalida, "cancelada"),
        ):
            documentos.enviar_por_correo(orden, self.comprador, "a@proveedora.test", "Orden", "Va")
        self.assertEqual(len(mail.outbox), 0)

    def test_borrador_reabierto_sale_con_los_datos_del_proveedor_de_hoy(self):
        """Consejo 2026-10-31: con el PDF antes de servicios.enviar, un borrador reabierto salía con el RFC congelado
        del envío anterior aunque el proveedor lo hubiera cambiado."""
        from djangom.contactos.models import Contacto

        orden = self.orden([partida(self.tornillo, "3")])
        orden = servicios.reabrir(servicios.enviar(orden, self.comprador), self.comprador)
        self.assertEqual(orden.datos_proveedor["rfc"], "PRV020202CD3")
        Contacto.objects.filter(pk=self.proveedor.pk).update(rfc="NUE990101XY2")
        vistos = []

        def pdf(o):
            vistos.append(documentos.html_de(o))
            return b"%PDF"

        with mock.patch.object(documentos, "pdf_de", side_effect=pdf):
            documentos.enviar_por_correo(orden, self.comprador, "a@proveedora.test", "Orden", "Va")
        self.assertIn("NUE990101XY2", vistos[0])
        self.assertNotIn("PRV020202CD3", vistos[0])


def una_por_una(preparadas):
    """El guardado de antes del banco de carga: save() por partida."""
    for p in preparadas:
        p.save()


class PartidasEnLoteTest(Base):
    CAMPOS = [c for c in servicios.CAMPOS_PARTIDA if c != "orden"]

    def partidas(self, n):
        productos = [self.tornillo, self.libro, self.flete]
        lista = [partida(productos[i % 3], str(i + 1), descuento_porcentaje=D(i % 3)) for i in range(n)]
        lista.append(partida(None, "1", "15.5", descripcion="Maniobra", fiscal={"iva": "16"}))
        return lista

    def foto(self, orden):
        return [tuple(getattr(p, c) for c in self.CAMPOS) for p in orden.partidas.order_by("posicion")]

    def editar(self, orden):
        actuales = [
            servicios.DatosPartida(
                producto=p.producto, descripcion=p.descripcion, cantidad=p.cantidad, costo_unitario=p.costo_unitario,
                descuento_porcentaje=p.descuento_porcentaje, id=p.pk,
            )
            for p in orden.partidas.select_related("producto")
        ]  # fmt: skip
        actuales[0].cantidad = D("7")
        return servicios.guardar_borrador(orden, self.comprador, {}, [actuales[0], *actuales[2:], partida(self.libro)])

    def test_el_lote_deja_las_partidas_identicas(self):
        """Banco de carga 2026-10-31: guardar_borrador hacía save() por partida con la orden bloqueada; en lote quedan
        los mismos campos (montos, posición, costo y copia del producto)."""
        en_lote = self.orden(self.partidas(5))
        with mock.patch.object(servicios, "_guardar_partidas", side_effect=una_por_una):
            antes = self.orden(self.partidas(5))
        self.assertEqual(self.foto(en_lote), self.foto(antes))
        en_lote = self.editar(en_lote)
        with mock.patch.object(servicios, "_guardar_partidas", side_effect=una_por_una):
            antes = self.editar(antes)
        self.assertEqual(self.foto(en_lote), self.foto(antes))
        self.assertEqual([p.posicion for p in en_lote.partidas.all()], list(range(1, 7)))

    def test_guardar_no_crece_con_las_partidas(self):
        """Banco de carga 2026-10-31: alta y edición del borrador con N partidas cuestan lo mismo que con 3N."""
        self.orden(self.partidas(1))  # la primera llena las memorias de ContentType y de la serie
        alta = [consultas(lambda n=n: self.orden(self.partidas(n))) for n in (4, 12)]
        self.assertEqual(alta[0], alta[1])
        ordenes = [self.orden(self.partidas(n)) for n in (4, 12)]
        edicion = [consultas(lambda o=o: self.editar(o)) for o in ordenes]
        self.assertEqual(edicion[0], edicion[1])
