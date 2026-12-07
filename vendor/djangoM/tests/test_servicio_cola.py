"""djangom.servicio, la cola: el rol limitado ve lo suyo y lo sin asignar, toma de ahí, y de dos a la vez gana una."""

import threading
from unittest import skipUnless

from django.contrib.auth import get_user_model
from django.contrib.messages import get_messages
from django.core.exceptions import ValidationError
from django.db import connections
from django.test import TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from djangom import acciones
from djangom.acciones.models import Evento
from djangom.auditoria.models import Registro
from djangom.contactos.models import Contacto
from djangom.servicio import consultas, servicios
from djangom.servicio.models import Estado, Ticket
from tests.servicio_base import Base
from tests.test_folios import _admite_hilos
from tests.test_inventario_hilos import TodoAHilos  # noqa: F401 - el router de abajo la pide por ruta


def url(nombre, *args):
    return reverse(f"djangom_servicio:{nombre}", args=args)


class VistaLimitadaTests(Base):
    def setUp(self):
        self.mio = self.ticket(asunto="Mío", asignado=self.beto)
        self.ajeno = self.ticket(asunto="Ajeno", asignado=self.carla)
        self.libre = self.ticket(asunto="Libre")
        self.cerrado = self.ticket(asunto="Cerrado sin asignar")
        Ticket.objects.filter(pk=self.cerrado.pk).update(estado=self.e["cerrado"])

    def test_ve_lo_suyo_y_la_cola_pero_no_lo_ajeno_ni_lo_cerrado(self):
        pks = {t["id"] for t in self.correr("servicio.listado", self.beto, {"grupo": "todos"}).salida["tickets"]}
        self.assertEqual(pks, {self.mio.pk, self.libre.pk})

    def test_lo_asignado_a_otro_sigue_en_404(self):
        self.client.force_login(self.beto)
        self.assertEqual(self.client.get(url("detalle", self.ajeno.pk)).status_code, 404)
        self.assertEqual(self.client.get(url("detalle", self.cerrado.pk)).status_code, 404)
        self.assertEqual(self.client.get(url("detalle", self.libre.pk)).status_code, 200)
        with self.assertRaises(acciones.NoEncontrado):
            self.correr("servicio.detalle", self.beto, {"id": self.ajeno.pk})

    def test_sin_el_alcance_ve_todo(self):
        pks = {t.pk for t in consultas.cola(self.jefa)}
        self.assertEqual(pks, {self.libre.pk})

    def test_la_cola_en_python_y_como_accion(self):
        otro = self.ticket(asunto="Vence antes")
        Ticket.objects.filter(pk=otro.pk).update(vence_resolucion=timezone.now())
        self.assertEqual([t.pk for t in consultas.cola(self.beto)], [otro.pk, self.libre.pk])
        hecho = self.correr("servicio.cola", self.beto)
        self.assertEqual([t["id"] for t in hecho.salida["tickets"]], [otro.pk, self.libre.pk])

    def test_leer_una_cola_con_texto_de_fuera_contamina(self):
        from djangom.acciones.models import Ejecucion

        limpia = self.correr("servicio.cola", self.beto)
        self.assertFalse(Ejecucion.objects.get(pk=limpia.ejecucion).contaminado)
        Ticket.objects.filter(pk=self.libre.pk).update(contaminado=True)
        sucia = self.correr("servicio.cola", self.beto)
        self.assertTrue(Ejecucion.objects.get(pk=sucia.ejecucion).contaminado)

    def test_indicadores_cuentan_lo_suyo_y_la_cola(self):
        cifras = self.correr("servicio.indicadores", self.beto).salida
        self.assertEqual(cifras["abiertos"], 2)


class TomarTests(Base):
    def test_tomar_asigna_publica_y_deja_bitacora(self):
        t = self.ticket()
        hecho = self.correr("servicio.tomar", self.beto, {"id": t.pk})
        self.assertEqual(hecho.salida["asignado"], self.beto.pk)
        t.refresh_from_db()
        self.assertEqual(t.asignado, self.beto)
        evento = Evento.objects.get(nombre="servicio.asignado")
        self.assertEqual((evento.object_id, evento.datos["salida"]["asignado"]), (str(t.pk), self.beto.pk))
        self.assertEqual(evento.ejecucion.via, "mcp")
        registro = Registro.objects.filter(object_id=str(t.pk)).order_by("-pk").first()
        self.assertEqual(registro.usuario, self.beto)
        self.assertIn("asignado", registro.cambios)

    def test_el_que_llega_tarde_recibe_el_motivo(self):
        t = self.ticket()
        self.correr("servicio.tomar", self.beto, {"id": t.pk})
        with self.assertRaisesMessage(acciones.NoEncontrado, "otra persona ya lo tomó"):
            self.correr("servicio.tomar", self.carla, {"id": t.pk})
        with self.assertRaisesMessage(acciones.ErrorDeAccion, "Otra persona ya tomó"):
            self.correr("servicio.tomar", self.jefa, {"id": t.pk})
        t.refresh_from_db()
        self.assertEqual(t.asignado, self.beto)

    def test_perder_en_medio_de_la_llamada_es_regla_de_negocio(self):
        """Los dos leyeron el ticket libre; cuando la segunda escribe, ya tiene dueño."""
        t = self.ticket()
        visto_por_carla = Ticket.objects.get(pk=t.pk)
        servicios.tomar(t, self.beto)
        with self.assertRaisesMessage(ValidationError, "Otra persona ya tomó"):
            servicios.tomar(visto_por_carla, self.carla)
        t.refresh_from_db()
        self.assertEqual(t.asignado, self.beto)

    def test_un_id_que_no_existe_da_el_mismo_texto_que_uno_tomado(self):
        t = self.ticket(asignado=self.carla)
        textos = []
        for pk in (t.pk, 999_999):
            with self.assertRaises(acciones.NoEncontrado) as error:
                self.correr("servicio.tomar", self.beto, {"id": pk})
            textos.append(error.exception.mensaje.replace(str(pk), "N"))
        self.assertEqual(textos[0], textos[1])

    def test_retomar_lo_propio_no_repite_el_evento(self):
        t = self.ticket()
        self.correr("servicio.tomar", self.beto, {"id": t.pk})
        self.assertTrue(self.correr("servicio.tomar", self.beto, {"id": t.pk}).repetida)
        self.assertEqual(Evento.objects.filter(nombre="servicio.asignado").count(), 1)

    def test_lo_cerrado_no_se_toma(self):
        t = self.ticket()
        Ticket.objects.filter(pk=t.pk).update(estado=self.e["cerrado"])
        with self.assertRaisesMessage(acciones.ErrorDeAccion, "ya no está abierto"):
            self.correr("servicio.tomar", self.jefa, {"id": t.pk})
        with self.assertRaises(acciones.NoEncontrado):
            self.correr("servicio.tomar", self.beto, {"id": t.pk})

    def test_quien_solo_ve_no_toma(self):
        t = self.ticket()
        with self.assertRaises(acciones.SinPermiso):
            self.correr("servicio.tomar", self.lector, {"id": t.pk})
        self.client.force_login(self.lector)
        self.assertEqual(self.client.post(url("tomar", t.pk)).status_code, 403)


class PantallaTests(Base):
    def test_tomar_desde_la_lista(self):
        t = self.ticket()
        self.client.force_login(self.beto)
        r = self.client.get(url("lista"), {"asignado": "sin"})
        self.assertContains(r, url("tomar", t.pk))
        self.assertContains(r, 'aria-current="page">Por tomar')
        r = self.client.post(url("tomar", t.pk))
        self.assertRedirects(r, url("detalle", t.pk), fetch_redirect_response=False)
        t.refresh_from_db()
        self.assertEqual(t.asignado, self.beto)

    def test_quien_perdio_vuelve_a_la_lista_con_el_motivo(self):
        t = self.ticket(asignado=self.carla)
        self.client.force_login(self.beto)
        r = self.client.post(url("tomar", t.pk))
        self.assertRedirects(r, url("lista"), fetch_redirect_response=False)
        self.assertIn("otra persona ya lo tomó", [str(m) for m in get_messages(r.wsgi_request)][0])
        t.refresh_from_db()
        self.assertEqual(t.asignado, self.carla)

    def test_el_lector_no_ve_el_boton(self):
        t = self.ticket()
        self.client.force_login(self.lector)
        self.assertNotContains(self.client.get(url("lista")), url("tomar", t.pk))
        self.assertEqual(self.client.get(url("detalle", t.pk)).status_code, 404)


@skipUnless(_admite_hilos("hilos"), "La base «hilos» tiene que ser Postgres o SQLite en archivo para correr hilos.")
@override_settings(DATABASE_ROUTERS=["tests.test_inventario_hilos.TodoAHilos"])
class TomarAlaVezTest(TransactionTestCase):
    """Con hilos de verdad, no con objetos viejos: los dos llegan al UPDATE."""

    databases = {"hilos"}

    def test_de_dos_a_la_vez_gana_una(self):
        Usuario = get_user_model()
        ana = Usuario.objects.create_superuser("ana", password="x")
        eva = Usuario.objects.create_superuser("eva", password="x")
        estado, _ = Estado.objects.get_or_create(nombre="Nuevo", defaults={"grupo": "abierto", "orden": 1})
        contacto = Contacto.objects.create(tipo="empresa", nombre="Cliente")
        t = Ticket.objects.create(folio="TKT-1", asunto="Libre", contacto=contacto, estado=estado)
        barrera = threading.Barrier(2)
        ganadores, errores = [], []

        def tomar(usuario):
            try:
                barrera.wait()
                ganadores.append(servicios.tomar(Ticket.objects.get(pk=t.pk), usuario).asignado)
            except Exception as error:  # noqa: BLE001 - la prueba reporta cualquier error del hilo
                errores.append(error)
            finally:
                connections.close_all()

        hilos = [threading.Thread(target=tomar, args=(u,)) for u in (ana, eva)]
        for hilo in hilos:
            hilo.start()
        for hilo in hilos:
            hilo.join(timeout=60)

        self.assertEqual((len(ganadores), len(errores)), (1, 1), [repr(e) for e in errores])
        self.assertIsInstance(errores[0], ValidationError)
        self.assertIn("Otra persona ya tomó", errores[0].messages[0])
        t.refresh_from_db()
        self.assertEqual(t.asignado, ganadores[0])
