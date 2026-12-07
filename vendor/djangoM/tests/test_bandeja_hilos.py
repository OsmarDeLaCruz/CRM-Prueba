"""djangom.bandeja con hilos de verdad: el mismo webhook repetido a la vez y dos mensajes nuevos de una persona nueva no
duplican nada, y dos trabajos sobre un saliente no lo mandan dos veces. Sobre el alias «hilos», como test_inventario_hilos."""

import json
import threading
import time
from unittest import mock, skipUnless

from django.db import connections
from django.test import Client, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from djangom.bandeja import canales, entrada, salida
from djangom.bandeja.models import (
    Bandeja,
    Conversacion,
    Direccion,
    EstadoEntrega,
    EventoEntrante,
    IdentidadDeCanal,
    Mensaje,
)
from tests.bandeja_base import AJUSTES, CanalDoble, entrante, firmar
from tests.test_folios import _admite_hilos


class TodoAHilos:
    def db_for_read(self, model, **hints):
        return "hilos"

    def db_for_write(self, model, **hints):
        return "hilos"

    def allow_relation(self, *args, **hints):
        return True


@skipUnless(_admite_hilos("hilos"), "La base «hilos» tiene que ser Postgres o SQLite en archivo para correr hilos.")
@override_settings(DATABASE_ROUTERS=["tests.test_bandeja_hilos.TodoAHilos"], ROOT_URLCONF="tests.bandeja_urls",
                   DJANGOM=AJUSTES)  # fmt: skip
class ConcurrenciaTest(TransactionTestCase):
    databases = {"hilos"}

    def setUp(self):
        canales.registrar(CanalDoble)
        self.addCleanup(canales.quitar, CanalDoble.slug)
        CanalDoble.enviados, CanalDoble.guion = [], []
        self.bandeja = Bandeja.objects.create(nombre="Ventas", canal="doble", credencial="doble")

    def a_la_vez(self, tareas):
        barrera = threading.Barrier(len(tareas))
        resultados, errores = [], []

        def correr(tarea):
            try:
                barrera.wait()
                resultados.append(tarea())
            except Exception as error:  # noqa: BLE001 - la prueba reporta cualquier error del hilo
                errores.append(error)
            finally:
                connections.close_all()

        hilos = [threading.Thread(target=correr, args=(t,)) for t in tareas]
        for hilo in hilos:
            hilo.start()
        for hilo in hilos:
            hilo.join(30)
        return resultados, errores

    def post(self, *entradas, id_evento):
        cuerpo = json.dumps({"id_evento": id_evento, "entradas": list(entradas)}).encode()
        return Client().post(reverse("djangom_bandeja:webhook", args=[self.bandeja.clave]), cuerpo,
                             content_type="application/json", headers={"X-Firma": firmar(cuerpo)}).status_code  # fmt: skip

    def test_el_mismo_webhook_a_la_vez(self):
        resultados, errores = self.a_la_vez([lambda: self.post(entrante(), id_evento="e1")] * 6)
        self.assertEqual(errores, [])
        self.assertEqual(resultados, [200] * 6)
        self.assertEqual(EventoEntrante.objects.count(), 1)
        self.assertEqual(Mensaje.objects.count(), 1)
        self.assertEqual(Conversacion.objects.get().sin_leer, 1)

    def test_el_mismo_mensaje_en_eventos_distintos_a_la_vez(self):
        tareas = [lambda i=i: self.post(entrante(), id_evento=f"e{i}") for i in range(6)]
        resultados, errores = self.a_la_vez(tareas)
        self.assertEqual(errores, [])
        self.assertEqual(resultados, [200] * 6)
        self.assertEqual(EventoEntrante.objects.filter(procesado_en__isnull=False).count(), 6)
        self.assertEqual(Mensaje.objects.count(), 1)

    def test_mensajes_de_una_persona_nueva_a_la_vez(self):
        tareas = [lambda i=i: self.post(entrante(f"m{i}"), id_evento=f"e{i}") for i in range(6)]
        resultados, errores = self.a_la_vez(tareas)
        self.assertEqual(errores, [])
        self.assertEqual(resultados, [200] * 6)
        self.assertEqual(IdentidadDeCanal.objects.count(), 1)
        c = Conversacion.objects.get()
        self.assertEqual((c.mensajes.count(), c.sin_leer), (6, 6))

    def test_procesar_el_mismo_evento_a_la_vez(self):
        evento = EventoEntrante.objects.create(bandeja=self.bandeja, id_evento="e1",
                                               crudo=json.dumps({"entradas": [entrante()]}).encode())  # fmt: skip
        hechos, errores = self.a_la_vez([lambda: entrada.procesar(evento.pk)] * 4)
        self.assertEqual(errores, [])
        self.assertEqual(Mensaje.objects.count(), 1)
        self.assertEqual(hechos.count(True), 1)

    def test_dos_trabajos_de_envio_a_la_vez(self):
        conversacion = Conversacion.objects.create(
            bandeja=self.bandeja, identidad=IdentidadDeCanal.objects.create(bandeja=self.bandeja, id_externo="p")
        )
        m = Mensaje.objects.create(bandeja=self.bandeja, conversacion=conversacion, direccion=Direccion.SALIENTE,
                                   cuerpo="Hola", estado=EstadoEntrega.EN_COLA, proximo_intento=timezone.now())  # fmt: skip
        _, errores = self.a_la_vez([lambda: salida.enviar(m.pk)] * 4)
        self.assertEqual(errores, [])
        self.assertEqual(len(CanalDoble.enviados), 1)

    def test_un_saliente_que_confirma_tarde_no_lo_rebasa_el_siguiente(self):
        """Consejo sobre el orden de salida: el orden es por `pk`, y en Postgres (READ COMMITTED) un saliente con `pk`
        menor que confirma después no lo vería el reclamo del siguiente. `crear_saliente` bloquea la conversación hasta
        confirmar: el segundo espera y, cuando inserta, el primero ya se ve."""
        if connections["hilos"].vendor != "postgresql":
            self.skipTest("SQLite serializa a los escritores sin FOR UPDATE: esta prueba solo dice algo en Postgres.")
        conversacion = Conversacion.objects.create(
            bandeja=self.bandeja, identidad=IdentidadDeCanal.objects.create(bandeja=self.bandeja, id_externo="p")
        )
        creado, visto = threading.Event(), {}
        crear = Mensaje.objects.create

        def crear_lento(**campos):
            # A tarda entre su INSERT y lo demás de su transacción, que es cuando B podía colarse y confirmar antes.
            mensaje = crear(**campos)
            if campos.get("cuerpo") == "A":
                visto["a"] = mensaje.pk
                creado.set()
                time.sleep(0.8)
            return mensaje

        def primero():
            salida.crear_saliente(conversacion, cuerpo="A")

        def segundo():
            creado.wait(10)
            salida.crear_saliente(conversacion, cuerpo="B")
            visto["a_confirmado"] = Mensaje.objects.filter(pk=visto["a"]).exists()

        with mock.patch.object(Mensaje.objects, "create", side_effect=crear_lento):
            _, errores = self.a_la_vez([primero, segundo])
        self.assertEqual(errores, [])
        self.assertTrue(visto["a_confirmado"], "B se insertó mientras A seguía sin confirmar")
        self.assertEqual([m.cuerpo for m in CanalDoble.enviados], ["A", "B"])
