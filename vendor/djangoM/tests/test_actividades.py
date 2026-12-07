"""djangom.actividades: servicios auditados, agenda, formularios en página, htmx y JSON, include y recordatorios.

Portadas de cimejal (crm/tests/test_agenda.py, TareasTests y RecordatoriosTests, y la lógica de completar_tarea):
la agenda agrupa vencidas, hoy y próximas; el filtro de responsable con «Yo» por defecto; un parámetro raro no da 500
(hallazgo 27: «²» pasaba str.isdigit() y int() tronaba); el resumen diario llega una sola vez por día, con dry-run, con
--fecha, y un envío fallido no se marca para que el reintento lo mande; completar con «siguiente paso» y el doble
envío que no cierra dos veces; no se agenda ni se reprograma al pasado, y una vencida se propone para hoy.

Nuevas: el día de la zona horaria del proyecto cerca de la medianoche (America/Mexico_City, UTC-6), la idempotencia
del recordatorio frente a una corrida simultánea, el seguimiento encadenado sobre el mismo objeto, el alcance «solo
las mías» salvo administrar, la bitácora escrita por cada servicio, el objeto relacionado por GenericFK (pk entera y
UUID, lista de modelos permitidos), y cada vista respondiendo en página, en htmx y en JSON.
"""

from datetime import UTC, date, datetime, time, timedelta
from io import StringIO
from unittest import mock

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.management import call_command
from django.core.management.base import CommandError
from django.db import IntegrityError, transaction
from django.template import Context, Template
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from djangom import permisos
from djangom.actividades import servicios
from djangom.actividades.apps import registrar_permisos
from djangom.actividades.models import (
    Actividad,
    Estado,
    EstadoRecordatorio,
    RecordatorioEnviado,
    tipo_por_defecto,
    tipos,
)
from djangom.auditoria.bitacora import Evento, historial, ultimo_paso_a
from djangom.permisos import registro
from tests.app_prueba.models import CasoUuid, Persona

User = get_user_model()
JSON = {"HTTP_X_REQUESTED_WITH": "XMLHttpRequest", "HTTP_ACCEPT": "application/json"}
HTMX = {"HTTP_HX_REQUEST": "true"}

pantallas = override_settings(ROOT_URLCONF="tests.actividades_urls", LOGIN_URL="/entrar/")


def url(nombre, *args):
    return reverse(f"djangom_actividades:{nombre}", args=args)


class Base(TestCase):
    """Registra el módulo «actividades» y tres roles; deja el registro como estaba al terminar."""

    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(registro.restaurar, registro.copia())
        registrar_permisos()
        # Persona, el registro del que cuelgan actividades, necesita módulo: sin él solo el administrador lo toma.
        permisos.registrar_modulo("clientes", "Clientes", modelos=[Persona])
        permisos.registrar_rol("agenda", "Agenda", {"actividades": "editar", "clientes": "ver"})
        permisos.registrar_rol("lectura", "Lectura de actividades", {"actividades": "ver", "clientes": "ver"})
        permisos.registrar_rol("coordinacion", "Coordinación", {"actividades": "administrar", "clientes": "ver"})
        super().setUpClass()

    @classmethod
    def setUpTestData(cls):
        permisos.sincronizar()
        cls.hoy = timezone.localdate()
        cls.ana = cls.usuario("ana", "agenda", "Ana", "Ramírez")
        cls.beto = cls.usuario("beto", "agenda", "Beto", "Ruiz")
        cls.carla = cls.usuario("carla", "coordinacion", "Carla", "Soto")
        cls.lalo = cls.usuario("lalo", "lectura", "Lalo", "Paz")
        cls.nadie = User.objects.create_user("nadie", "nadie@ejemplo.test")
        cls.cliente = Persona.objects.create(nombre="Cliente Uno")

    @classmethod
    def usuario(cls, nombre, rol, first, last):
        u = User.objects.create_user(nombre, f"{nombre}@ejemplo.test", first_name=first, last_name=last)
        permisos.asignar_rol(u, rol)
        return u

    def act(self, dias: int, titulo: str, **extra) -> Actividad:
        datos = {"responsable": self.ana, "creada_por": self.ana}
        datos.update(extra)
        return Actividad.objects.create(titulo=titulo, vence=self.hoy + timedelta(days=dias), **datos)


# --- Servicios -------------------------------------------------------------------------------------------------


class CrearTests(Base):
    def test_crear_con_valores_por_defecto_y_auditoria(self):
        a = servicios.crear(self.ana, titulo="  Llamar a proveedor ", vence=self.hoy)
        self.assertEqual(
            (a.titulo, a.tipo, a.responsable, a.creada_por), ("Llamar a proveedor", "tarea", self.ana, self.ana)
        )
        self.assertEqual(a.estado, Estado.PENDIENTE)
        registro_alta = historial(a).get()
        self.assertEqual(registro_alta.evento, Evento.CREADO)
        self.assertEqual(registro_alta.usuario, self.ana)
        self.assertEqual(registro_alta.cambios["titulo"], [None, "Llamar a proveedor"])
        self.assertEqual(registro_alta.cambios["responsable"][1]["pk"], self.ana.pk)

    def test_objeto_relacionado_por_genericfk_entero_y_uuid(self):
        a = servicios.crear(self.ana, titulo="Visita", vence=self.hoy, objeto=self.cliente, responsable=self.beto)
        self.assertEqual((a.objeto, a.objeto_texto, a.responsable), (self.cliente, "Cliente Uno", self.beto))
        self.assertEqual(list(servicios.del_objeto(self.cliente)), [a])
        caso = CasoUuid.objects.create()
        b = servicios.crear(self.ana, titulo="Revisar caso", vence=self.hoy, objeto=caso)
        self.assertEqual(b.object_id, caso.pk.hex)
        self.assertEqual(Actividad.objects.get(pk=b.pk).objeto, caso)
        self.assertEqual(list(servicios.del_objeto(caso)), [b])
        self.assertEqual(servicios.objeto_de_ref(servicios.ref_de(caso)), caso)

    def test_modelos_permitidos(self):
        with override_settings(DJANGOM={"ACTIVIDADES_MODELOS": ["app_prueba.Persona"]}):
            servicios.crear(self.ana, titulo="Sí", vence=self.hoy, objeto=self.cliente)
            caso = CasoUuid.objects.create()
            with self.assertRaisesMessage(ValueError, "app_prueba.casouuid"):
                servicios.crear(self.ana, titulo="No", vence=self.hoy, objeto=caso)
            self.assertIsNone(servicios.objeto_de_ref(servicios.ref_de(caso)))
            self.assertEqual(servicios.objeto_de_ref(servicios.ref_de(self.cliente)), self.cliente)
        for ref in ("", "x", "app_prueba.persona:", "app_prueba.persona:abc", "nada.nada:1", "auth.user:999999"):
            self.assertIsNone(servicios.objeto_de_ref(ref), ref)

    def test_validacion(self):
        with self.assertRaisesMessage(ValueError, "título"):
            servicios.crear(self.ana, titulo="  ", vence=self.hoy)
        with self.assertRaisesMessage(ValueError, "Tipo"):
            servicios.crear(self.ana, titulo="X", vence=self.hoy, tipo="inventado")
        self.assertFalse(Actividad.objects.exists())

    def test_tipos_configurables_sin_migracion(self):
        propios = [("cita", "Cita"), ("cobro", "Cobranza")]
        with override_settings(DJANGOM={"ACTIVIDADES_TIPOS": propios, "ACTIVIDADES_TIPO_DEFECTO": "cobro"}):
            self.assertEqual(tipos(), propios)
            self.assertEqual(tipo_por_defecto(), "cobro")
            a = servicios.crear(self.ana, titulo="Cobrar", vence=self.hoy)
            self.assertEqual(a.get_tipo_display(), "Cobranza")
        with override_settings(DJANGOM={"ACTIVIDADES_TIPOS": propios, "ACTIVIDADES_TIPO_DEFECTO": "no"}):
            self.assertEqual(tipo_por_defecto(), "cita")
        self.assertEqual([v for v, _ in tipos()], ["llamada", "correo", "reunion", "visita", "tarea", "otro"])

    def test_restricciones_de_la_base(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            Actividad.objects.create(titulo="Sin cierre", vence=self.hoy, estado=Estado.HECHA)
        with self.assertRaises(IntegrityError), transaction.atomic():
            Actividad.objects.create(titulo="Objeto a medias", vence=self.hoy, object_id="5")


class CerrarTests(Base):
    def test_completar_con_siguiente_encadena_el_seguimiento(self):
        """cimejal completar_tarea: la siguiente hereda objeto, tipo y responsable y apunta a la anterior."""
        a = servicios.crear(self.ana, titulo="Llamar", vence=self.hoy, tipo="llamada", objeto=self.cliente)
        sig = servicios.completar(
            a, self.ana, "Pidió cotización", siguiente={"titulo": "Enviar cotización", "vence": self.hoy + timedelta(2)}
        )
        a.refresh_from_db()
        self.assertEqual((a.estado, a.resultado, a.cerrada_por), (Estado.HECHA, "Pidió cotización", self.ana))
        self.assertIsNotNone(a.cerrada_en)
        self.assertEqual((sig.anterior, sig.objeto, sig.tipo, sig.responsable), (a, self.cliente, "llamada", self.ana))
        tercera = servicios.completar(
            sig,
            self.beto,
            siguiente={"titulo": "Confirmar", "vence": self.hoy, "tipo": "correo", "responsable": self.beto},
        )
        self.assertEqual([x.titulo for x in a.siguientes.all()], ["Enviar cotización"])
        self.assertEqual(tercera.anterior.anterior, a)
        self.assertEqual((tercera.tipo, tercera.responsable), ("correo", self.beto))
        self.assertEqual(servicios.del_objeto(self.cliente).count(), 3)

    def test_auditoria_del_cierre_y_ultimo_paso(self):
        a = servicios.crear(self.ana, titulo="Llamar", vence=self.hoy)
        servicios.completar(a, self.ana, "Listo")
        paso = historial(a).first()
        self.assertEqual((paso.evento, paso.estado_campo, paso.estado_valor), (Evento.ESTADO, "estado", "hecha"))
        self.assertEqual(paso.nota, "Listo")
        anotada = Actividad.objects.annotate(hecha_el=ultimo_paso_a(Actividad, "estado", Estado.HECHA)).get(pk=a.pk)
        self.assertEqual(anotada.hecha_el, paso.fecha)

    def test_doble_cierre_no_cierra_dos_veces(self):
        a = servicios.crear(self.ana, titulo="Llamar", vence=self.hoy)
        vieja = Actividad.objects.get(pk=a.pk)
        servicios.completar(a, self.ana)
        for operacion in (
            lambda: servicios.completar(vieja, self.ana, siguiente={"titulo": "X", "vence": self.hoy}),
            lambda: servicios.cancelar(vieja, self.ana),
            lambda: servicios.reprogramar(vieja, self.ana, self.hoy + timedelta(1)),
            lambda: servicios.editar(vieja, self.ana, titulo="Otro"),
        ):
            with self.assertRaises(servicios.ActividadCerrada):
                operacion()
        self.assertEqual(Actividad.objects.count(), 1)
        self.assertEqual(historial(a).filter(evento=Evento.ESTADO).count(), 1)

    def test_cancelar_con_motivo(self):
        a = servicios.crear(self.ana, titulo="Visita", vence=self.hoy)
        servicios.cancelar(a, self.beto, "Ya no aplica")
        self.assertEqual((a.estado, a.resultado, a.cerrada_por), (Estado.CANCELADA, "Ya no aplica", self.beto))
        paso = historial(a).first()
        self.assertEqual((paso.estado_valor, paso.nota, paso.usuario), ("cancelada", "Ya no aplica", self.beto))

    def test_reprogramar_audita_y_conserva_la_hora(self):
        a = servicios.crear(self.ana, titulo="Junta", vence=self.hoy, hora=time(10, 0))
        servicios.reprogramar(a, self.ana, self.hoy + timedelta(3), motivo="Lo pidió el cliente")
        self.assertEqual((a.vence, a.hora), (self.hoy + timedelta(3), time(10, 0)))
        paso = historial(a).first()
        self.assertEqual((paso.evento, list(paso.cambios), paso.nota), (Evento.CAMPO, ["vence"], "Lo pidió el cliente"))
        servicios.reprogramar(a, self.ana, a.vence, hora=None)
        self.assertIsNone(Actividad.objects.get(pk=a.pk).hora)
        self.assertEqual(list(historial(a).first().cambios), ["hora"])

    def test_editar_registra_solo_lo_que_cambio(self):
        a = servicios.crear(self.ana, titulo="Junta", vence=self.hoy)
        antes = historial(a).count()
        servicios.editar(a, self.ana, titulo="Junta", notas="")
        self.assertEqual(historial(a).count(), antes)
        servicios.editar(a, self.carla, titulo="Junta mensual", responsable=self.beto)
        self.assertEqual(sorted(historial(a).first().cambios), ["responsable", "titulo"])
        self.assertEqual(Actividad.objects.get(pk=a.pk).responsable, self.beto)
        with self.assertRaisesMessage(ValueError, "estado"):
            servicios.editar(a, self.ana, estado=Estado.HECHA)


class ZonaHorariaTests(Base):
    """El día es el de America/Mexico_City (UTC-6): a las 23:30 locales ya es el día siguiente en UTC."""

    def en(self, instante_utc: datetime):
        return mock.patch("django.utils.timezone.now", return_value=instante_utc)

    def test_vence_hoy_cerca_de_medianoche(self):
        a = Actividad.objects.create(titulo="Cierre de mes", vence=date(2026, 10, 15), responsable=self.ana)
        with self.en(datetime(2026, 10, 16, 5, 30, tzinfo=UTC)):  # 15 oct 23:30 local
            self.assertEqual(timezone.localdate(), date(2026, 10, 15))
            self.assertEqual(list(servicios.de_hoy()), [a])
            self.assertFalse(servicios.vencidas().exists())
            self.assertFalse(a.vencida)
            self.assertEqual(servicios.cuando(a), "Hoy")
        with self.en(datetime(2026, 10, 16, 6, 30, tzinfo=UTC)):  # 16 oct 00:30 local
            self.assertEqual(list(servicios.vencidas()), [a])
            self.assertTrue(a.vencida)
            self.assertEqual(servicios.cuando(a), "Venció ayer")

    def test_agenda_y_cerradas_de_hoy_en_dia_local(self):
        a = Actividad.objects.create(
            titulo="Llamar", vence=date(2026, 10, 15), responsable=self.ana, creada_por=self.ana
        )
        with self.en(datetime(2026, 10, 16, 5, 30, tzinfo=UTC)):
            servicios.completar(a, self.ana)
            agenda = servicios.agenda(Actividad.objects.all())
            self.assertEqual([x.titulo for x in agenda.grupo("cerradas").actividades], ["Llamar"])
        with self.en(datetime(2026, 10, 16, 6, 30, tzinfo=UTC)):
            self.assertEqual(servicios.agenda(Actividad.objects.all()).grupo("cerradas").total, 0)

    def test_el_comando_resume_el_dia_local(self):
        Actividad.objects.create(titulo="Llamar", vence=date(2026, 10, 15), responsable=self.ana)
        with self.en(datetime(2026, 10, 16, 5, 30, tzinfo=UTC)):
            call_command("enviar_recordatorios", stdout=StringIO())
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn("del 15 de octubre: 1 para hoy", mail.outbox[0].subject)
        self.assertTrue(RecordatorioEnviado.objects.filter(usuario=self.ana, fecha=date(2026, 10, 15)).exists())


# --- Agenda --------------------------------------------------------------------------------------------------------


@pantallas
class AgendaTests(Base):
    def setUp(self):
        self.client.force_login(self.ana)

    def grupos(self, params=None, usuario=None):
        if usuario:
            self.client.force_login(usuario)
        resp = self.client.get(url("agenda"), params or {})
        self.assertEqual(resp.status_code, 200)
        return {g.clave: [a.titulo for a in g.actividades] for g in resp.context["agenda"].grupos}

    def test_agrupa_vencidas_hoy_proximas_y_cerradas(self):
        self.act(-2, "Llamada atrasada")
        self.act(0, "Visita de hoy", hora=time(11, 30), tipo="visita")
        self.act(1, "Correo de mañana", tipo="correo")
        self.act(30, "Seguimiento lejano")
        hecha = self.act(0, "Ya hecha")
        servicios.completar(hecha, self.ana)
        g = self.grupos()
        self.assertEqual(g["vencidas"], ["Llamada atrasada"])
        self.assertEqual(g["hoy"], ["Visita de hoy"])
        self.assertEqual(g["proximas"], ["Correo de mañana", "Seguimiento lejano"])
        self.assertEqual(g["cerradas"], ["Ya hecha"])
        html = self.client.get(url("agenda")).content.decode()
        self.assertIn(url("completar", Actividad.objects.get(titulo="Visita de hoy").pk), html)
        self.assertIn("Venció hace 2 días", html)
        self.assertIn("Hoy · 11:30", html)
        self.assertIn('id="g-vencidas"', html)

    def test_filtro_responsable_con_yo_por_defecto(self):
        self.act(0, "De Ana")
        self.act(0, "De Beto", responsable=self.beto, creada_por=self.beto)
        self.act(0, "Que Ana le pasó a Beto", responsable=self.beto)
        self.assertEqual(self.grupos()["hoy"], ["De Ana"])
        # Quien no administra: «todas» son las suyas y las que asignó; un id ajeno no abre nada.
        self.assertEqual(sorted(self.grupos({"responsable": "todas"})["hoy"]), ["De Ana", "Que Ana le pasó a Beto"])
        self.assertEqual(
            sorted(self.grupos({"responsable": str(self.beto.pk)})["hoy"]), ["De Ana", "Que Ana le pasó a Beto"]
        )
        # Quien administra ve al equipo y filtra por persona; su propio id es «Yo».
        self.assertEqual(len(self.grupos({"responsable": "todas"}, self.carla)["hoy"]), 3)
        self.assertEqual(
            sorted(self.grupos({"responsable": str(self.beto.pk)})["hoy"]), ["De Beto", "Que Ana le pasó a Beto"]
        )
        resp = self.client.get(url("agenda"), {"responsable": str(self.carla.pk)})
        self.assertEqual(resp.context["filtros"]["responsable"], "yo")
        selector = resp.content.decode().split('name="responsable"')[1].split("</select>")[0]
        self.assertIn(f'value="{self.beto.pk}">Beto Ruiz</option>', selector)
        self.assertNotIn(f'value="{self.carla.pk}"', selector)

    def test_parametros_raros_no_dan_500(self):
        """cimejal hallazgo 27: «²» pasaba str.isdigit() y int() tronaba con 500."""
        self.client.force_login(self.carla)
        for params in (
            {"responsable": "²"},
            {"responsable": "٣"},
            {"responsable": "9" * 25},
            {"tipo": "inventado"},
            {"periodo": "rango", "desde": "0026-01-01"},
            {"periodo": "mes", "mes": "2026-13"},
        ):
            resp = self.client.get(url("agenda"), params)
            self.assertEqual(resp.status_code, 200, params)
        self.assertEqual(
            self.client.get(url("agenda"), {"responsable": "²"}).context["filtros"]["responsable"], "todas"
        )

    def test_filtro_tipo_y_periodo(self):
        self.act(0, "Llamada de hoy", tipo="llamada")
        self.act(0, "Visita de hoy", tipo="visita")
        fuera = self.hoy.replace(day=1) + timedelta(days=70)
        Actividad.objects.create(titulo="Otro mes", vence=fuera, responsable=self.ana)
        self.assertEqual(self.grupos({"tipo": "visita"})["hoy"], ["Visita de hoy"])
        g = self.grupos({"periodo": "mes", "mes": f"{fuera:%Y-%m}"})
        self.assertEqual((g["hoy"], g["proximas"]), ([], ["Otro mes"]))
        resp = self.client.get(url("agenda"), {"periodo": "mes", "mes": f"{self.hoy:%Y-%m}"})
        self.assertNotIn("Otro mes", [a.titulo for g in resp.context["agenda"].grupos for a in g.actividades])
        self.assertContains(resp, "Quitar periodo")
        resp = self.client.get(url("agenda"), {"periodo": "rango", "desde": "1999-01-01", "hasta": "1999-02-01"})
        self.assertContains(resp, "Se ignoró una fecha")

    def test_sin_periodo_las_proximas_tienen_tope(self):
        for i in range(3):
            self.act(5 + i, f"Futura {i}")
        with override_settings(DJANGOM={"ACTIVIDADES_PROXIMAS_MAX": 2}):
            resp = self.client.get(url("agenda"))
        proximas = resp.context["agenda"].grupo("proximas")
        self.assertEqual((len(proximas.actividades), proximas.total, proximas.ocultas), (2, 3, 1))
        self.assertContains(resp, "Y 1 más.")

    def test_vacia(self):
        resp = self.client.get(url("agenda"))
        self.assertContains(resp, "Nada pendiente")
        self.assertContains(resp, url("nueva"))

    def test_permisos_y_alcance(self):
        de_beto = self.act(0, "De Beto", responsable=self.beto, creada_por=self.beto)
        self.assertEqual(self.client.get(url("detalle", de_beto.pk)).status_code, 404)
        self.assertEqual(self.client.post(url("completar", de_beto.pk), **JSON).status_code, 404)
        self.assertEqual(Actividad.objects.get(pk=de_beto.pk).estado, Estado.PENDIENTE)
        self.client.force_login(self.carla)
        self.assertEqual(self.client.get(url("detalle", de_beto.pk)).status_code, 200)
        # Solo lectura: ve su agenda pero no escribe.
        self.client.force_login(self.lalo)
        self.assertEqual(self.client.get(url("agenda")).status_code, 200)
        self.assertNotContains(self.client.get(url("agenda")), url("nueva"))
        self.assertEqual(self.client.post(url("nueva"), {"titulo": "X"}, **JSON).status_code, 403)
        # Sin rol: 403; sin sesión: al login.
        self.client.force_login(self.nadie)
        self.assertEqual(self.client.get(url("agenda")).status_code, 403)
        self.client.logout()
        self.assertRedirects(
            self.client.get(url("agenda")), f"/entrar/?next={url('agenda')}", fetch_redirect_response=False
        )


# --- Formularios en página, htmx y JSON -----------------------------------------------------------------------------


@pantallas
class FormulariosTests(Base):
    def setUp(self):
        self.client.force_login(self.ana)

    def datos(self, **extra):
        return {"tipo": "llamada", "titulo": "Llamar a cliente", "vence": self.hoy.isoformat(), "hora": "", **extra}

    def test_alta_en_pagina(self):
        resp = self.client.get(url("nueva"))
        self.assertContains(resp, "<html")
        self.assertContains(resp, f'min="{self.hoy.isoformat()}"')
        self.assertContains(resp, '<option value="" selected>Yo</option>', html=False)
        resp = self.client.post(url("nueva"), self.datos(next=url("agenda")))
        self.assertRedirects(resp, url("agenda"), fetch_redirect_response=False)
        a = Actividad.objects.get()
        self.assertEqual((a.responsable, a.creada_por, a.tipo), (self.ana, self.ana, "llamada"))
        avisos = [str(m) for m in self.client.get(url("agenda")).context["messages"]]
        self.assertTrue(avisos[0].startswith("Actividad agendada para el "))

    def test_alta_invalida_en_pagina_conserva_lo_escrito(self):
        ayer = (self.hoy - timedelta(1)).isoformat()
        resp = self.client.post(url("nueva"), self.datos(vence=ayer, titulo="Algo"))
        self.assertEqual(resp.status_code, 422)
        self.assertContains(resp, "La fecha no puede ser en el pasado.", status_code=422)
        self.assertContains(resp, 'value="Algo"', status_code=422)
        resp = self.client.post(url("nueva"), self.datos(vence="0026-10-16"))
        self.assertContains(resp, "Revisa el año", status_code=422)
        self.assertFalse(Actividad.objects.exists())

    def test_alta_por_htmx(self):
        resp = self.client.get(url("nueva"), HTTP_HX_CURRENT_URL="http://testserver/personas/1/", **HTMX)
        html = resp.content.decode()
        self.assertNotIn("<html", html)
        self.assertIn(f'hx-post="{url("nueva")}"', html)
        self.assertIn('name="next" value="/personas/1/"', html)
        resp = self.client.post(url("nueva"), self.datos(titulo=""), **HTMX)
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Escribe qué hay que hacer.")
        self.assertNotContains(resp, "<html")
        resp = self.client.post(url("nueva"), self.datos(next="/personas/1/"), **HTMX)
        self.assertEqual((resp.status_code, resp["HX-Redirect"]), (204, "/personas/1/"))
        self.assertEqual(Actividad.objects.count(), 1)

    def test_alta_por_json(self):
        resp = self.client.post(url("nueva"), self.datos(responsable=str(self.beto.pk)), **JSON)
        datos = resp.json()
        self.assertTrue(datos["ok"])
        a = Actividad.objects.get(pk=datos["id"])
        self.assertEqual((a.responsable, a.creada_por), (self.beto, self.ana))
        resp = self.client.post(url("nueva"), self.datos(titulo="", vence=""), **JSON)
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(set(resp.json()["errores"]), {"titulo", "vence"})

    def test_alta_sobre_un_objeto(self):
        ref = servicios.ref_de(self.cliente)
        resp = self.client.get(url("nueva"), {"objeto": ref})
        self.assertContains(resp, "Agendar actividad · Cliente Uno")
        self.assertContains(resp, f'name="objeto" value="{ref}"')
        resp = self.client.post(url("nueva"), self.datos(objeto=ref))
        self.assertRedirects(resp, f"/personas/{self.cliente.pk}/", fetch_redirect_response=False)
        self.assertEqual(Actividad.objects.get().objeto, self.cliente)
        for malo in ("app_prueba.persona:999", "auth.user:abc", "basura"):
            self.assertEqual(self.client.get(url("nueva"), {"objeto": malo}).status_code, 404, malo)
        with override_settings(DJANGOM={"ACTIVIDADES_MODELOS": ["app_prueba.ficha"]}):
            self.assertEqual(self.client.get(url("nueva"), {"objeto": ref}).status_code, 404)

    def test_completar_con_un_clic(self):
        a = self.act(0, "Llamar")
        resp = self.client.post(url("completar", a.pk), {"next": url("agenda")})
        self.assertRedirects(resp, url("agenda"), fetch_redirect_response=False)
        self.assertEqual(Actividad.objects.get(pk=a.pk).estado, Estado.HECHA)
        resp = self.client.post(url("completar", a.pk), **JSON)
        self.assertEqual((resp.status_code, resp.json()["error"]), (400, "Esa actividad ya estaba cerrada."))

    def test_completar_con_siguiente_paso(self):
        a = self.act(0, "Llamar", objeto_texto="Cliente Uno", content_type=None)
        resp = self.client.get(url("completar", a.pk), **HTMX)
        self.assertContains(resp, 'name="programar_siguiente"')
        resp = self.client.post(url("completar", a.pk), {"programar_siguiente": "on"}, **JSON)
        self.assertEqual(set(resp.json()["errores"]), {"sig_titulo", "sig_vence"})
        manana = (self.hoy + timedelta(1)).isoformat()
        datos = {
            "resultado": "Ok",
            "programar_siguiente": "on",
            "sig_titulo": "Enviar contrato",
            "sig_vence": manana,
            "sig_tipo": "correo",
        }
        resp = self.client.post(url("completar", a.pk), datos, **JSON)
        sig = Actividad.objects.get(pk=resp.json()["siguiente"])
        self.assertEqual((sig.anterior_id, sig.tipo, sig.responsable), (a.pk, "correo", self.ana))
        self.assertIn("Siguiente paso agendado", resp.json()["mensaje"])

    def test_reprogramar(self):
        vencida = self.act(-3, "Atrasada", hora=time(9, 0))
        resp = self.client.get(url("reprogramar", vencida.pk))
        self.assertContains(resp, f'value="{self.hoy.isoformat()}"')  # una vencida se propone para hoy
        resp = self.client.post(url("reprogramar", vencida.pk), {"vence": vencida.vence.isoformat()}, **JSON)
        self.assertEqual(resp.json()["errores"], {"vence": ["La fecha no puede ser en el pasado."]})
        nueva = self.hoy + timedelta(2)
        resp = self.client.post(url("reprogramar", vencida.pk), {"vence": nueva.isoformat(), "motivo": "Viaje"}, **HTMX)
        self.assertEqual(resp.status_code, 204)
        vencida.refresh_from_db()
        self.assertEqual((vencida.vence, vencida.hora), (nueva, time(9, 0)))  # sin el campo hora se conserva

    def test_cancelar_y_editar_cerrada(self):
        a = self.act(1, "Visita")
        resp = self.client.post(url("cancelar", a.pk), {"motivo": "Cambió de planes"}, **JSON)
        self.assertTrue(resp.json()["ok"])
        self.assertEqual(Actividad.objects.get(pk=a.pk).estado, Estado.CANCELADA)
        resp = self.client.post(url("editar", a.pk), {"titulo": "Otra"}, **JSON)
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(Actividad.objects.get(pk=a.pk).titulo, "Visita")

    def test_editar_vencida_sin_moverle_la_fecha(self):
        a = self.act(-2, "Atrasada")
        datos = {"tipo": "tarea", "titulo": "Atrasada, con nota", "vence": a.vence.isoformat(), "notas": "Urgente"}
        resp = self.client.post(url("editar", a.pk), datos, **JSON)
        self.assertTrue(resp.json()["ok"], resp.content)
        a.refresh_from_db()
        self.assertEqual((a.titulo, a.notas, a.responsable), ("Atrasada, con nota", "Urgente", self.ana))
        self.assertEqual(sorted(historial(a).first().cambios), ["notas", "titulo"])

    def test_detalle_con_seguimiento_e_historial(self):
        a = servicios.crear(self.ana, titulo="Llamar", vence=self.hoy, objeto=self.cliente)
        sig = servicios.completar(a, self.ana, "Hecho", siguiente={"titulo": "Visitar", "vence": self.hoy})
        resp = self.client.get(url("detalle", sig.pk))
        self.assertContains(resp, "Seguimiento")
        self.assertContains(resp, url("detalle", a.pk))
        self.assertContains(resp, f'href="/personas/{self.cliente.pk}/"')
        self.assertContains(resp, "creó el registro")


# --- Include y etiquetas ---------------------------------------------------------------------------------------------


@pantallas
class IncludeTests(Base):
    def test_ficha_con_sus_actividades(self):
        self.client.force_login(self.ana)
        servicios.crear(self.ana, titulo="Llamar", vence=self.hoy, objeto=self.cliente)
        hecha = servicios.crear(self.ana, titulo="Enviar folleto", vence=self.hoy, objeto=self.cliente)
        servicios.completar(hecha, self.ana)
        servicios.crear(self.ana, titulo="De otro registro", vence=self.hoy)
        html = self.client.get(self.cliente.get_absolute_url()).content.decode()
        self.assertIn("Llamar", html)
        self.assertIn("Últimas cerradas (1)", html)
        self.assertNotIn("De otro registro", html)
        ref = servicios.ref_de(self.cliente)
        self.assertIn(f"{url('nueva')}?objeto={ref.replace(':', '%3A')}&amp;next=/personas/{self.cliente.pk}/", html)

    def test_sin_permiso_no_pinta_nada(self):
        servicios.crear(self.ana, titulo="Llamar", vence=self.hoy, objeto=self.cliente)
        self.client.force_login(self.nadie)
        html = self.client.get(self.cliente.get_absolute_url()).content.decode()
        self.assertNotIn("dm-actividades-objeto", html)
        self.client.force_login(self.beto)  # ve el módulo, pero la actividad es de Ana
        html = self.client.get(self.cliente.get_absolute_url()).content.decode()
        self.assertIn("Sin actividades pendientes.", html)

    def test_conteo_de_vencidas_para_el_menu(self):
        self.act(-1, "Vencida 1")
        self.act(-5, "Vencida 2")
        self.act(-1, "De Beto", responsable=self.beto)
        self.act(0, "De hoy")
        request = RequestFactory().get("/")
        request.user = self.ana
        plantilla = Template("{% load djangom_actividades %}{% actividades_vencidas as n %}{{ n }}")
        with self.assertNumQueries(1):
            self.assertEqual(plantilla.render(Context({"request": request})), "2")
            self.assertEqual(plantilla.render(Context({"request": request})), "2")  # una consulta por petición


# --- Recordatorios -------------------------------------------------------------------------------------------------


@pantallas
@override_settings(
    DJANGOM={"ACTIVIDADES_URL_BASE": "https://crm.ejemplo.test/"}, DEFAULT_FROM_EMAIL="avisos@ejemplo.test"
)
class RecordatoriosTests(Base):
    def correr(self, *args) -> str:
        salida = StringIO()
        call_command("enviar_recordatorios", *args, stdout=salida, stderr=StringIO())
        return salida.getvalue()

    def para(self, correo):
        return [m for m in mail.outbox if m.to == [correo]]

    def test_envia_a_quien_tiene_pendientes(self):
        vencida = self.act(-1, "Llamada vencida")
        self.act(0, "Visita de hoy", hora=time(11, 30), objeto_texto="Cliente Uno", content_type=None)
        self.act(1, "Correo de mañana")
        self.act(2, "Pasado mañana no entra")
        self.correr()
        correo = self.para("ana@ejemplo.test")[0]
        self.assertIn("1 vencida, 1 para hoy, 1 para mañana", correo.subject)
        self.assertEqual(correo.from_email, "avisos@ejemplo.test")
        self.assertIn(f"https://crm.ejemplo.test{url('detalle', vencida.pk)}", correo.body)
        self.assertIn("Venció ayer", correo.body)
        self.assertIn("Hoy · 11:30", correo.body)
        self.assertIn("Cliente Uno", correo.body)
        self.assertNotIn("Pasado mañana no entra", correo.body)
        html, tipo = correo.alternatives[0]
        self.assertEqual(tipo, "text/html")
        self.assertIn(f"https://crm.ejemplo.test{url('agenda')}", html)
        self.assertEqual(RecordatorioEnviado.objects.get(usuario=self.ana, fecha=self.hoy).num_actividades, 3)
        self.assertEqual(len(mail.outbox), 1)

    def test_no_duplica_el_mismo_dia(self):
        self.act(0, "Visita de hoy")
        self.correr()
        salida = self.correr()
        self.assertEqual(len(self.para("ana@ejemplo.test")), 1)
        self.assertIn("ya recibió", salida)
        self.assertEqual(RecordatorioEnviado.objects.filter(usuario=self.ana).count(), 1)

    def test_corrida_simultanea_no_envia_dos_veces(self):
        """La marca se toma antes de enviar: si otra corrida ya la tomó, la restricción única detiene el envío."""
        self.act(0, "Visita de hoy")
        with mock.patch.object(RecordatorioEnviado.objects, "create", side_effect=IntegrityError("único")):
            salida = self.correr()
        self.assertEqual(mail.outbox, [])
        self.assertIn("0 enviados, 1 ya enviados antes", salida)

    def test_dry_run_no_envia_ni_marca(self):
        self.act(0, "Visita de hoy")
        salida = self.correr("--dry-run", "-v", "2")
        self.assertEqual(mail.outbox, [])
        self.assertFalse(RecordatorioEnviado.objects.exists())
        self.assertIn("ana@ejemplo.test", salida)
        self.assertIn("Visita de hoy", salida)

    def test_sin_correo_inactivo_o_sin_permiso_no_recibe(self):
        sin_correo = User.objects.create_user("x", "")
        permisos.asignar_rol(sin_correo, "agenda")
        inactivo = User.objects.create_user("y", "y@ejemplo.test", is_active=False)
        permisos.asignar_rol(inactivo, "agenda")
        for responsable in (sin_correo, inactivo, self.nadie):
            self.act(0, f"De {responsable.username}", responsable=responsable)
        self.correr()
        self.assertEqual(mail.outbox, [])

    def test_opcion_fecha(self):
        self.act(3, "Tarea futura")
        dia = self.hoy + timedelta(days=5)
        self.correr("--fecha", dia.isoformat())
        self.assertIn("1 vencida", mail.outbox[0].subject)
        self.assertTrue(RecordatorioEnviado.objects.filter(usuario=self.ana, fecha=dia).exists())
        with self.assertRaises(CommandError):
            self.correr("--fecha", "30/09/2026")

    def test_envio_fallido_no_marca_y_el_reintento_si_envia(self):
        self.act(0, "Visita de hoy")
        with mock.patch("django.core.mail.EmailMultiAlternatives.send", side_effect=OSError("SMTP caído")):
            with self.assertRaises(CommandError):
                self.correr()
        self.assertFalse(RecordatorioEnviado.objects.exists())
        self.correr()
        self.assertEqual(len(self.para("ana@ejemplo.test")), 1)
        self.assertTrue(RecordatorioEnviado.objects.filter(usuario=self.ana).exists())

    def test_el_correo_sale_fuera_de_la_transaccion(self):
        """T1-04, hatch-crm ab1cc09: mandar dentro de transaction.atomic retenía el candado de escritura mientras
        tardaba SMTP. El aviso se aparta antes en transacción corta y el correo sale con la marca ya cerrada."""
        from django.db import connection

        self.act(0, "Visita de hoy")
        base = len(connection.atomic_blocks)
        vistos = []

        def enviar(correo, fail_silently=False):
            marca = RecordatorioEnviado.objects.get(usuario=self.ana)
            vistos.append((len(connection.atomic_blocks) - base, marca.estado))
            return 1

        with mock.patch("django.core.mail.EmailMultiAlternatives.send", enviar):
            self.correr()
        self.assertEqual(vistos, [(0, EstadoRecordatorio.APARTADO)])
        self.assertEqual(RecordatorioEnviado.objects.get(usuario=self.ana).estado, EstadoRecordatorio.ENVIADO)

    def apartar(self, minutos):
        return RecordatorioEnviado.objects.create(
            usuario=self.ana, fecha=self.hoy, correo="ana@ejemplo.test", estado=EstadoRecordatorio.APARTADO,
            enviado_en=timezone.now() - timedelta(minutes=minutos),
        )  # fmt: skip

    def test_apartado_huerfano_se_reintenta(self):
        """Auditoría 2026-11-08: si el proceso moría entre apartar y mandar, la marca quedaba «apartado» y el resumen
        de ese día se perdía. Pasado ACTIVIDADES_APARTADO_VENCE_MIN, la siguiente corrida lo vuelve a apartar y manda;
        antes del plazo, no (otra corrida puede estar mandándolo)."""
        self.act(0, "Visita de hoy")
        marca = self.apartar(10)
        self.assertIn("1 ya enviados antes", self.correr())
        self.assertEqual(mail.outbox, [])
        RecordatorioEnviado.objects.filter(pk=marca.pk).update(enviado_en=timezone.now() - timedelta(minutes=31))
        self.assertIn("1 enviados", self.correr())
        self.assertEqual(len(self.para("ana@ejemplo.test")), 1)
        marca.refresh_from_db()
        self.assertEqual(marca.estado, EstadoRecordatorio.ENVIADO)
        with override_settings(DJANGOM={"ACTIVIDADES_APARTADO_VENCE_MIN": 5}):
            RecordatorioEnviado.objects.filter(pk=marca.pk).update(
                estado=EstadoRecordatorio.APARTADO, enviado_en=timezone.now() - timedelta(minutes=6)
            )
            self.correr()
        self.assertEqual(len(self.para("ana@ejemplo.test")), 2)

    def test_huerfana_la_toma_una_sola_corrida(self):
        """Dos corridas ven la misma huérfana: el UPDATE va condicionado a su estado y su fecha, así que la segunda ya
        no la encuentra y no manda."""
        self.act(0, "Visita de hoy")
        marca = self.apartar(60)
        original = RecordatorioEnviado.objects.filter

        def otra_corrida_primero(*args, **kwargs):
            qs = original(*args, **kwargs)
            if kwargs.get("estado") == EstadoRecordatorio.APARTADO and "usuario" in kwargs:
                original(pk=marca.pk).update(enviado_en=timezone.now())  # la otra corrida la reapartó
            return qs

        with mock.patch.object(RecordatorioEnviado.objects, "filter", side_effect=otra_corrida_primero):
            salida = self.correr()
        self.assertEqual(mail.outbox, [])
        self.assertIn("0 enviados, 1 ya enviados antes", salida)

    def test_el_fallo_no_suelta_la_marca_que_otra_corrida_reaparto(self):
        """Auditoría 2026-11-08: si SMTP tardaba más que ACTIVIDADES_APARTADO_VENCE_MIN, otra corrida reapartaba la
        marca y mandaba; al fallar, la primera la borraba por instancia y una tercera corrida volvía a mandar. Soltar
        y cerrar van condicionados a la fila, el estado «apartado» y el `enviado_en` con que se apartó."""
        self.act(0, "Visita de hoy")
        otra = timezone.now() + timedelta(minutes=40)

        def lenta_y_fallida(correo, fail_silently=False):
            RecordatorioEnviado.objects.filter(usuario=self.ana).update(enviado_en=otra)  # la otra corrida la tomó
            raise OSError("SMTP caído")

        with mock.patch("django.core.mail.EmailMultiAlternatives.send", lenta_y_fallida):
            with self.assertRaises(CommandError):
                self.correr()
        marca = RecordatorioEnviado.objects.get(usuario=self.ana)
        self.assertEqual((marca.estado, marca.enviado_en), (EstadoRecordatorio.APARTADO, otra))

        def lenta(correo, fail_silently=False):
            RecordatorioEnviado.objects.filter(usuario=self.ana).update(enviado_en=otra + timedelta(minutes=40))
            return 1

        marca.enviado_en = timezone.now() - timedelta(minutes=60)
        marca.save()
        with mock.patch("django.core.mail.EmailMultiAlternatives.send", lenta):
            self.correr()
        marca.refresh_from_db()
        self.assertEqual(marca.estado, EstadoRecordatorio.APARTADO)  # la cierra quien la tiene ahora
