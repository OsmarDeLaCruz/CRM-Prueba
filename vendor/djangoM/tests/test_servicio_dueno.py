"""djangom.servicio, revisión de seguridad del 2026-11-06: quien no administra solo escribe en lo suyo; de la cola solo se
sale con `tomar`, y la revisión va dentro de la fila bloqueada porque otra persona puede tomar entre la carga y la escritura.
La parte «sin asignar» del alcance es de quien puede tomar: con solo `servicio.ver` no se ve la cola."""

from django.contrib.auth.models import AnonymousUser
from django.core.exceptions import ValidationError
from django.test import override_settings
from django.urls import reverse

from djangom import acciones, contexto
from djangom.auditoria.models import Registro
from djangom.servicio import consultas, servicios
from djangom.servicio.models import Comentario, Ticket
from tests.servicio_base import AJUSTES, Base


def url(nombre, *args):
    return reverse(f"djangom_servicio:{nombre}", args=args)


class EscrituraBase(Base):
    def foto(self, t):
        fila = Ticket.objects.get(pk=t.pk)
        return (
            fila.asignado_id, fila.estado_id, fila.prioridad, fila.asunto, Comentario.objects.filter(ticket=t).count(),
            Registro.objects.filter(object_id=str(t.pk)).count(),
        )  # fmt: skip

    def escrituras(self, usuario):
        """Todo lo que escribe en un ticket, en `servicios`, con el usuario dado."""
        destino = self.e["proceso"]
        return {
            "editar": lambda t: servicios.editar(t, usuario, {"asunto": "Otro"}),
            "asignar": lambda t: servicios.asignar(t, self.jefa, usuario),
            "cambiar_estado": lambda t: servicios.cambiar_estado(t, destino, usuario),
            "cambiar_prioridad": lambda t: servicios.cambiar_prioridad(t, "urgente", usuario),
            "comentar": lambda t: servicios.comentar(t, usuario, "Hola"),
            "reabrir": lambda t: servicios.reabrir(t, usuario),
        }

    def preparado(self, nombre, **campos):
        """Un ticket en el que esa escritura aplica: lo único que la detiene es de quién es."""
        t = self.ticket(**campos)
        if nombre == "reabrir":
            Ticket.objects.filter(pk=t.pk).update(estado=self.e["cerrado"])
        return Ticket.objects.select_related("estado").get(pk=t.pk)


class ServiciosTests(EscrituraBase):
    def test_en_la_cola_nadie_limitado_escribe_sin_tomar(self):
        for nombre, escribir in self.escrituras(self.beto).items():
            with self.subTest(nombre):
                t = self.preparado(nombre)
                antes = self.foto(t)
                with self.assertRaisesMessage(ValidationError, "no se puede tomar" if nombre == "reabrir" else "tómalo"):
                    escribir(t)
                self.assertEqual(self.foto(t), antes)

    def test_lo_de_otra_persona_no_se_escribe(self):
        for nombre, escribir in self.escrituras(self.beto).items():
            with self.subTest(nombre):
                t = self.preparado(nombre, asignado=self.carla)
                antes = self.foto(t)
                with self.assertRaisesMessage(ValidationError, "otra persona"):
                    escribir(t)
                self.assertEqual(self.foto(t), antes)

    def test_la_revision_lee_la_fila_y_no_lo_que_se_cargo(self):
        """Beto cargó el ticket libre; Carla lo toma antes de que Beto escriba."""
        for nombre, escribir in self.escrituras(self.beto).items():
            if nombre == "reabrir":  # lo final no se toma
                continue
            with self.subTest(nombre):
                visto_por_beto = self.preparado(nombre)
                servicios.tomar(visto_por_beto, self.carla)
                visto_por_beto = Ticket.objects.select_related("estado").get(pk=visto_por_beto.pk)
                visto_por_beto.asignado_id = None
                antes = self.foto(visto_por_beto)
                with self.assertRaisesMessage(ValidationError, "otra persona"):
                    escribir(visto_por_beto)
                self.assertEqual(self.foto(visto_por_beto), antes)

    def test_lo_propio_se_escribe_completo(self):
        for nombre, escribir in self.escrituras(self.beto).items():
            with self.subTest(nombre):
                t = self.preparado(nombre, asignado=self.beto)
                antes = self.foto(t)
                escribir(t)
                self.assertNotEqual(self.foto(t), antes)
        t = self.ticket(asignado=self.beto)
        servicios.asignar(t, None, self.beto)
        self.assertIsNone(Ticket.objects.get(pk=t.pk).asignado_id)

    def test_quien_administra_escribe_en_todo(self):
        for campos in ({}, {"asignado": self.carla}):
            for nombre, escribir in self.escrituras(self.jefa).items():
                with self.subTest(nombre, campos=campos):
                    t = self.preparado(nombre, **campos)
                    antes = self.foto(t)
                    escribir(t)
                    self.assertNotEqual(self.foto(t), antes)

    def test_sin_usuario_es_el_sistema_y_no_se_revisa(self):
        for nombre, escribir in self.escrituras(None).items():
            with self.subTest(nombre):
                t = self.preparado(nombre, asignado=self.carla)
                antes = self.foto(t)
                escribir(t)
                self.assertNotEqual(self.foto(t), antes)

    def test_la_cuenta_de_una_automatizacion_sigue_escribiendo_en_la_cola(self):
        """Repartir lo que llega es para lo que existe una regla, y su cuenta no es una persona que se salta la cola."""
        robot = acciones.crear_cuenta_de_servicio("robot-servicio", "agente")
        t = self.ticket()
        with contexto.usar(via="automatizacion", token_id="automatizacion:1:1"):
            servicios.asignar(t, self.carla, robot)
        self.assertEqual(Ticket.objects.get(pk=t.pk).asignado, self.carla)

    def test_la_regla_completa_por_acciones(self):
        robot = acciones.crear_cuenta_de_servicio("robot-servicio", "agente")
        t = self.ticket()
        hecho = acciones.ejecutar(
            "servicio.asignar", robot, {"id": t.pk, "asignado": self.carla.pk}, via="automatizacion", token_id="automatizacion:1:1"
        )
        self.assertEqual(hecho.salida["asignado"], self.carla.pk)

    def test_esa_cuenta_por_otra_via_no(self):
        robot = acciones.crear_cuenta_de_servicio("robot-servicio", "agente")
        t = self.ticket()
        with contexto.usar(via="mcp", token_id="1"), self.assertRaisesMessage(ValidationError, "tómalo"):
            servicios.asignar(t, self.carla, robot)

    def test_sin_pk_no_empata_con_un_ticket_sin_asignar(self):
        """Consejo del 2026-11-06: `None == None` daba permiso sobre la cola a quien no tiene id."""
        t = self.ticket()
        self.assertFalse(servicios.puede_escribir(t, AnonymousUser()))

    def test_sin_usuario_escribe_el_sistema_tambien_lo_externo(self):
        """El cliente nunca es un `usuario` limitado: su comentario entra sin usuario o lo captura quien atiende el ticket."""
        t = self.ticket()
        servicios.comentar(t, None, "Sigue sin encender", publico=True, externo=True, autor_externo="Cliente")
        self.assertTrue(Comentario.objects.get(ticket=t).externo)

    def test_lo_final_sin_asignar_no_manda_a_tomar_lo_que_no_se_puede_tomar(self):
        t = self.preparado("reabrir")
        with self.assertRaisesMessage(ValidationError, "no se puede tomar"):
            servicios.reabrir(t, self.beto)

    @override_settings(DJANGOM={**AJUSTES, "SERVICIO_ALCANCE_POR_ASIGNADO": False})
    def test_sin_el_alcance_no_hay_rol_limitado(self):
        t = self.ticket(asignado=self.carla)
        servicios.comentar(t, self.beto, "Colaboran todos")
        self.assertEqual(Comentario.objects.filter(ticket=t).count(), 1)


class AccionesTests(EscrituraBase):
    def intentos(self, t):
        return {
            "servicio.asignar": {"id": t.pk, "asignado": self.beto.pk},
            "servicio.comentar": {"id": t.pk, "texto": "Hola"},
            "servicio.cambiar_estado": {"id": t.pk, "estado": self.e["proceso"].pk},
            "servicio.cambiar_prioridad": {"id": t.pk, "prioridad": "urgente"},
            "servicio.editar": {"id": t.pk, "asunto": "Otro"},
        }

    def test_una_toma_y_a_la_otra_ya_nada_le_entra(self):
        t = self.ticket()
        self.correr("servicio.tomar", self.carla, {"id": t.pk})
        antes = self.foto(t)
        for nombre, datos in self.intentos(t).items():
            with self.subTest(nombre), self.assertRaises(acciones.NoEncontrado):
                self.correr(nombre, self.beto, datos)
        self.assertEqual(self.foto(t), antes)

    def test_en_la_cola_cada_accion_dice_que_hay_que_tomar(self):
        t = self.ticket()
        antes = self.foto(t)
        for nombre, datos in self.intentos(t).items():
            with self.subTest(nombre), self.assertRaisesMessage(acciones.ErrorDeAccion, "tómalo"):
                self.correr(nombre, self.beto, datos)
        self.assertEqual(self.foto(t), antes)

    def test_tras_tomar_ya_escribe(self):
        t = self.ticket()
        self.correr("servicio.tomar", self.beto, {"id": t.pk})
        self.correr("servicio.comentar", self.beto, {"id": t.pk, "texto": "Hola"})
        self.correr("servicio.cambiar_estado", self.beto, {"id": t.pk, "estado": self.e["proceso"].pk})
        self.correr("servicio.asignar", self.beto, {"id": t.pk, "asignado": self.carla.pk})
        self.assertEqual(Ticket.objects.get(pk=t.pk).asignado, self.carla)

    def test_quien_administra_reasigna_lo_que_alguien_tomo(self):
        t = self.ticket(asignado=self.carla)
        self.correr("servicio.asignar", self.jefa, {"id": t.pk, "asignado": self.beto.pk})
        self.assertEqual(Ticket.objects.get(pk=t.pk).asignado, self.beto)


class PantallaTests(EscrituraBase):
    def test_el_detalle_de_la_cola_solo_ofrece_tomar(self):
        t = self.ticket()
        self.client.force_login(self.beto)
        r = self.client.get(url("detalle", t.pk))
        self.assertContains(r, url("tomar", t.pk))
        for nombre in ("comentar", "asignar", "estado", "prioridad", "editar"):
            self.assertNotContains(r, url(nombre, t.pk))

    def test_el_detalle_de_lo_propio_ofrece_todo(self):
        t = self.ticket(asignado=self.beto)
        self.client.force_login(self.beto)
        r = self.client.get(url("detalle", t.pk))
        for nombre in ("comentar", "asignar", "estado", "prioridad", "editar"):
            self.assertContains(r, url(nombre, t.pk))

    def test_escribir_por_la_pantalla_regresa_el_motivo(self):
        t = self.ticket()
        self.client.force_login(self.beto)
        r = self.client.post(url("comentar", t.pk), {"texto": "Hola"}, follow=True)
        self.assertContains(r, "tómalo")
        self.assertFalse(Comentario.objects.filter(ticket=t).exists())

    def test_guardar_el_formulario_de_la_cola_regresa_el_motivo(self):
        t = self.ticket()
        self.client.force_login(self.beto)
        r = self.client.post(url("editar", t.pk), {"asunto": "Otro", "descripcion": ""})
        self.assertContains(r, "tómalo", status_code=422)
        self.assertEqual(Ticket.objects.get(pk=t.pk).asunto, "No enciende")


class AlcanceTests(Base):
    def setUp(self):
        self.libre = self.ticket(asunto="Libre")
        self.suyo = self.ticket(asunto="Suyo", asignado=self.lector)

    def test_con_solo_ver_no_se_ve_la_cola(self):
        self.assertEqual(list(consultas.cola(self.lector)), [])
        self.assertEqual(self.correr("servicio.cola", self.lector).salida["tickets"], [])
        hecho = self.correr("servicio.listado", self.lector, {"grupo": "todos"})
        self.assertEqual([t["id"] for t in hecho.salida["tickets"]], [self.suyo.pk])
        with self.assertRaises(acciones.NoEncontrado):
            self.correr("servicio.detalle", self.lector, {"id": self.libre.pk})
        self.client.force_login(self.lector)
        self.assertEqual(self.client.get(url("detalle", self.libre.pk)).status_code, 404)

    def test_quien_puede_tomar_si_la_ve(self):
        self.assertEqual([t.pk for t in consultas.cola(self.beto)], [self.libre.pk])
