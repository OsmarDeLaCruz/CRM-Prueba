"""Conversaciones que esperan respuesta y conversaciones sin actividad (T2-05; gardenia, rescate de leads olvidados;
Creativo, cola «seis meses sin respuesta»).

Antes no había forma de saber si a una persona ya se le contestó: `Conversacion` solo guardaba el último entrante.
Ahora `ultimo_saliente_en` lo mantiene cada camino que crea, falla o reintenta un saliente, y un saliente fallido no
cuenta como respuesta."""

from datetime import timedelta
from importlib import import_module
from types import SimpleNamespace

from django.apps import apps
from django.db import connection
from django.utils import timezone

from djangom import acciones
from djangom.bandeja import consultas, salida, servicios
from djangom.bandeja.models import Conversacion, Direccion, EstadoEntrega, Mensaje
from djangom.canal_messenger import hilos
from tests.bandeja_base import Base, entrante


def hace(dias):
    return timezone.now() - timedelta(days=dias)


class UltimoSalienteTests(Base):
    def test_responder_lo_anota_y_un_fallo_lo_quita(self):
        c = self.conversacion()
        m = salida.crear_saliente(c, cuerpo="Hola")
        c.refresh_from_db()
        self.assertEqual(c.ultimo_saliente_en, m.momento)
        salida.avanzar(m, EstadoEntrega.FALLIDO, error="caído")
        c.refresh_from_db()
        self.assertIsNone(c.ultimo_saliente_en)
        servicios.reintentar(self.ana, m)
        c.refresh_from_db()
        self.assertEqual(c.ultimo_saliente_en, m.momento)

    def test_un_acuse_de_entrega_despues_del_fallo_lo_devuelve(self):
        c = self.conversacion()
        m = salida.crear_saliente(c, cuerpo="Hola")
        salida.avanzar(m, EstadoEntrega.FALLIDO)
        salida.avanzar(m, EstadoEntrega.ENTREGADO)
        c.refresh_from_db()
        self.assertEqual(c.ultimo_saliente_en, m.momento)

    def test_lo_escrito_desde_otra_app_cuenta_como_respuesta(self):
        momento = hace(1)
        m = hilos.registrar_de_otra_app(self.bandeja, "psid-1", "mid-1", direccion=Direccion.SALIENTE, tipo="texto",
                                        cuerpo="Ya te atiendo", momento=momento)  # fmt: skip
        self.assertEqual(Conversacion.objects.get(pk=m.conversacion_id).ultimo_saliente_en, momento)

    def test_la_migracion_llena_desde_los_mensajes(self):
        c = self.conversacion()
        viejo, nuevo = hace(3), hace(2)
        for momento, estado in ((viejo, EstadoEntrega.ENVIADO), (nuevo, EstadoEntrega.FALLIDO)):
            Mensaje.objects.create(bandeja=self.bandeja, conversacion=c, direccion=Direccion.SALIENTE, estado=estado,
                                   momento=momento)  # fmt: skip
        Mensaje.objects.create(bandeja=self.bandeja, conversacion=c, direccion=Direccion.NOTA, momento=hace(1))
        sin_salientes = self.conversacion(identidad="otra")
        Conversacion.objects.update(ultimo_saliente_en=hace(9))
        migracion = import_module("djangom.bandeja.migrations.0002_ultimo_saliente_en")
        migracion.llenar(apps, SimpleNamespace(connection=connection))
        self.assertEqual(Conversacion.objects.get(pk=c.pk).ultimo_saliente_en, viejo)
        self.assertIsNone(Conversacion.objects.get(pk=sin_salientes.pk).ultimo_saliente_en)


class ConsultasTests(Base):
    def esperando(self, usuario=None, **filtros):
        return list(consultas.esperando_respuesta(usuario or self.jefe, **filtros).values_list("pk", flat=True))

    def test_esperando_respuesta(self):
        nunca = self.conversacion("a", ultimo_entrante_en=hace(10))
        contestada = self.conversacion("b", ultimo_entrante_en=hace(5), ultimo_saliente_en=hace(4))
        volvio = self.conversacion("c", ultimo_entrante_en=hace(2), ultimo_saliente_en=hace(4))
        self.conversacion("d")  # La empezó el negocio: nadie espera.
        ajena = self.conversacion("e", bandeja=self.otra, ultimo_entrante_en=hace(1))
        self.assertEqual(self.esperando(), [nunca.pk, volvio.pk, ajena.pk])
        self.assertEqual(self.esperando(self.ana), [nunca.pk, volvio.pk])
        self.assertEqual(self.esperando(self.ana, desde=hace(3)), [volvio.pk])
        self.assertNotIn(contestada.pk, self.esperando())

    def test_esperando_respuesta_tras_el_webhook_y_la_respuesta(self):
        self.postear(entrante("m1", "p1"), id_evento="e1")
        c = Conversacion.objects.get()
        self.assertEqual(self.esperando(), [c.pk])
        with self.captureOnCommitCallbacks(execute=True):
            acciones.ejecutar("bandeja.responder", self.ana, {"id": c.pk, "texto": "Hola"}, via="mcp")
        self.assertEqual(self.esperando(), [])

    def test_sin_actividad(self):
        vieja = self.conversacion("a", ultima_actividad_en=hace(200))
        self.conversacion("b", ultima_actividad_en=hace(10))
        self.conversacion("c", bandeja=self.otra, ultima_actividad_en=hace(300))
        self.assertEqual(list(consultas.sin_actividad(self.ana, dias=180)), [vieja])
        self.assertEqual(list(consultas.sin_actividad(self.ana, antes_de=hace(100).date())), [vieja])
        with self.assertRaises(ValueError):
            consultas.sin_actividad(self.ana)


class AccionesTests(Base):
    def correr(self, nombre, usuario, datos=None):
        return acciones.ejecutar(nombre, usuario, datos or {}, via="mcp").salida

    def test_esperando_respuesta_con_periodo_de_mes(self):
        este = self.conversacion("a", ultimo_entrante_en=timezone.now())
        self.conversacion("b", ultimo_entrante_en=hace(400))
        self.conversacion("c", bandeja=self.otra, ultimo_entrante_en=timezone.now())
        hallado = self.correr("bandeja.esperando_respuesta", self.ana, {"atajo": "este_mes"})
        self.assertEqual([c["id"] for c in hallado["conversaciones"]], [este.pk])
        self.assertIn("ultimo_saliente_en", hallado["conversaciones"][0])

    def test_sin_actividad_por_fecha(self):
        vieja = self.conversacion("a", ultima_actividad_en=hace(200))
        self.conversacion("b")
        hallado = self.correr("bandeja.sin_actividad", self.ana, {"antes_de": hace(100).date().isoformat()})
        self.assertEqual([c["id"] for c in hallado["conversaciones"]], [vieja.pk])

    def test_lector_lee_y_sin_rol_no(self):
        self.correr("bandeja.esperando_respuesta", self.lector)
        with self.assertRaises(acciones.SinPermiso):
            self.correr("bandeja.sin_actividad", self.sin_rol, {"antes_de": "2026-01-01"})
