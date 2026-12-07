"""djangom.ventas con hilos de verdad: dos pestañas que editan las partidas del mismo borrador a la vez no se pisan.

Consejo 2026-10-16: agregar, quitar y mover partida leían las partidas antes de bloquear la venta; guardar_borrador
quita las que no vienen en la lista, así que la segunda pestaña borraba en silencio la partida que agregó la primera.
Corre sobre el alias «hilos» con el router de tests/test_inventario_hilos.py.
"""

import time
from unittest import mock, skipUnless

from django.contrib.auth import get_user_model
from django.test import TransactionTestCase, override_settings

from djangom.contactos.models import Contacto
from djangom.ventas import servicios
from tests import test_inventario_hilos
from tests.test_folios import _admite_hilos

from .ventas_base import AJUSTES, partida


@skipUnless(_admite_hilos("hilos"), "La base «hilos» tiene que ser Postgres o SQLite en archivo para correr hilos.")
@override_settings(DATABASE_ROUTERS=["tests.test_inventario_hilos.TodoAHilos"], DJANGOM=AJUSTES)
class PartidasConcurrentesTest(TransactionTestCase):
    databases = {"hilos"}
    a_la_vez = test_inventario_hilos.ConcurrenciaTest.a_la_vez

    def setUp(self):
        self.usuario = get_user_model().objects.create_user("vendedor", password="x")
        cliente = Contacto.objects.create(nombre="Cliente")
        self.venta = servicios.guardar_borrador(
            None, self.usuario, {"cliente": cliente}, [partida(None, "1", "10", descripcion="Base")]
        )

    def lento(self):
        """guardar_borrador con una pausa antes: ensancha la ventana entre leer las partidas y guardarlas."""
        real = servicios.guardar_borrador

        def guardar(*args, **kwargs):
            time.sleep(0.2)
            return real(*args, **kwargs)

        return mock.patch.object(servicios, "guardar_borrador", guardar)

    def agregar(self, descripcion):
        def tarea():
            return servicios.agregar_partida(
                self.venta, self.usuario, partida(None, "1", "10", descripcion=descripcion)
            )

        return tarea

    def test_dos_pestanas_agregan_a_la_vez(self):
        with self.lento():
            resultados, errores = self.a_la_vez([self.agregar("Flete"), self.agregar("Maniobra")])
        self.assertEqual((len(resultados), errores), (2, []))
        descripciones = set(self.venta.partidas.values_list("descripcion", flat=True))
        self.assertEqual(descripciones, {"Base", "Flete", "Maniobra"})

    def test_quitar_mientras_otra_pestana_agrega(self):
        base = self.venta.partidas.get()

        def quitar():
            return servicios.quitar_partida(base, self.usuario)

        with self.lento():
            resultados, errores = self.a_la_vez([quitar, self.agregar("Flete")])
        self.assertEqual((len(resultados), errores), (2, []))
        self.assertEqual(list(self.venta.partidas.values_list("descripcion", flat=True)), ["Flete"])

    def test_correo_que_falla_no_deja_la_venta_enviada(self):
        """Consejo final 2026-10-16, bloqueos 11 y 12: enviar_por_correo abría su transacción en «default»; con el
        router en otra base, `enviar` confirmaba solo y un correo que fallaba dejaba la cotización enviada."""
        from djangom.ventas import documentos
        from djangom.ventas.models import Estado

        with (
            mock.patch.object(documentos, "pdf_de", return_value=b"%PDF"),
            mock.patch.object(documentos.correo, "enviar_pdf", side_effect=OSError("SMTP caído")),
            self.assertRaises(OSError),
        ):
            documentos.enviar_por_correo(self.venta, self.usuario, "a@cliente.test", "Cotización", "Va")
        self.venta.refresh_from_db()
        self.assertEqual(self.venta.estado, Estado.BORRADOR)
