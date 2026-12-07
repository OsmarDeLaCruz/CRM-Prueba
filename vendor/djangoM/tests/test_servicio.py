"""djangom.servicio: reloj, transiciones, pausa, comentarios, indicadores e idempotencia de servicio.vencido.

Sin proyecto de origen. Reglas nuevas: lo ya vencido al pausar no se recorre (una pausa no borra un incumplimiento ni
vuelve a avisar), el asunto y los comentarios no llegan a bitácora ni eventos.
"""

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from io import StringIO
from types import SimpleNamespace

from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import SimpleTestCase
from django.utils import timezone

from djangom.acciones.models import Evento
from djangom.auditoria import historial
from djangom.periodo import periodo_mes
from djangom.servicio import indicadores, reloj, servicios
from djangom.servicio.models import AvisoVencimiento, Comentario, Estado, PoliticaTiempo, Ticket
from djangom.servicio.reloj import GrupoEstado
from tests.servicio_base import Base

T0 = datetime(2026, 11, 2, 9, 0, tzinfo=UTC)


def h(horas: float) -> datetime:
    return T0 + timedelta(hours=horas)


class RelojPuroTests(SimpleTestCase):
    def test_vencimiento_es_reloj_corrido(self):
        self.assertEqual(reloj.vencimiento(T0, 8), h(8))
        self.assertEqual(reloj.vencimiento(T0, 48), h(48))  # cruza la noche y el fin de semana: sin horario laboral
        self.assertEqual(reloj.vencimiento(T0, 8, pausa_segundos=3600), h(9))
        self.assertIsNone(reloj.vencimiento(T0, None))

    def test_vencido_en_la_frontera_y_cumplido(self):
        self.assertFalse(reloj.esta_vencido(h(8), h(8)))
        self.assertTrue(reloj.esta_vencido(h(8), h(8.01)))
        self.assertFalse(reloj.esta_vencido(None, h(99)))
        self.assertFalse(reloj.esta_vencido(h(8), h(99), cumplido=True))

    def test_detenido_compara_contra_la_pausa(self):
        self.assertFalse(reloj.esta_vencido(h(8), h(99), detenido_desde=h(2)))
        self.assertTrue(reloj.esta_vencido(h(8), h(99), detenido_desde=h(9)))

    def test_recorrer_solo_lo_que_no_habia_pasado(self):
        self.assertEqual(reloj.recorrer(h(8), h(2), h(5)), h(11))
        self.assertEqual(reloj.recorrer(h(8), h(8), h(10)), h(10))  # justo en la fecha aún no vencía
        self.assertEqual(reloj.recorrer(h(8), h(9), h(50)), h(8))
        self.assertIsNone(reloj.recorrer(None, h(2), h(5)))

    def test_transcurrido_sin_pausas(self):
        self.assertEqual(reloj.transcurrido(T0, h(10)), 36000)
        self.assertEqual(reloj.transcurrido(T0, h(10), pausa_segundos=3600), 32400)
        self.assertEqual(reloj.transcurrido(T0, h(10), 3600, detenido_desde=h(8)), 25200)
        self.assertEqual(reloj.transcurrido(T0, T0, 3600), 0)

    def test_de_ticket(self):
        t = SimpleNamespace(
            estado=SimpleNamespace(grupo=GrupoEstado.PROCESO), vence_respuesta=h(1), vence_resolucion=h(8),
            detenido_desde=None, primera_respuesta=None,
        )  # fmt: skip
        r = reloj.de_ticket(t, h(2))
        self.assertEqual((r.respuesta_vencida, r.resolucion_vencida, r.vencido), (True, False, True))
        t.primera_respuesta = h(0.5)
        self.assertFalse(reloj.de_ticket(t, h(2)).vencido)
        t.estado.grupo = GrupoEstado.RESUELTO
        self.assertFalse(reloj.de_ticket(t, h(99)).vencido)


class AltaTests(Base):
    def test_folio_vencimientos_y_bitacora(self):
        t = self.ticket(prioridad="alta")
        otro = self.ticket()
        self.assertRegex(t.folio, r"^TKT-\d+$")
        self.assertNotEqual(t.folio, otro.folio)
        self.assertEqual(t.estado.grupo, GrupoEstado.ABIERTO)
        self.assertEqual(t.vence_respuesta, t.creado + timedelta(hours=4))
        self.assertEqual(t.vence_resolucion, t.creado + timedelta(hours=24))
        self.assertEqual(historial(t).count(), 1)

    def test_sin_politica_no_vence(self):
        PoliticaTiempo.objects.filter(prioridad="baja").delete()
        t = self.ticket(prioridad="baja")
        self.assertIsNone(t.vence_resolucion)
        self.assertFalse(t.reloj.vencido)

    def test_sin_estado_inicial_es_regla(self):
        Estado.objects.filter(grupo="abierto").update(activo=False)
        with self.assertRaisesMessage(ValidationError, "No hay un estado activo"):
            self.ticket()

    def test_la_bitacora_no_lleva_texto_de_fuera(self):
        t = servicios.crear(
            self.jefa, {"contacto": self.cliente, "asunto": "SECRETO-A", "descripcion": "SECRETO-D"}, externo=True
        )
        servicios.editar(t, self.jefa, {"asunto": "SECRETO-B"})
        servicios.comentar(t, self.jefa, "SECRETO-C")
        texto = " ".join(f"{r.cambios} {r.nota} {r.objeto_texto}" for r in historial(t))
        self.assertNotIn("SECRETO", texto)


class TransicionesTests(Base):
    def test_tabla(self):
        g = GrupoEstado
        permitidas = [
            (g.ABIERTO, g.PROCESO), (g.ABIERTO, g.ESPERA), (g.ABIERTO, g.RESUELTO), (g.ABIERTO, g.CERRADO),
            (g.PROCESO, g.ABIERTO), (g.ESPERA, g.PROCESO), (g.ESPERA, g.RESUELTO), (g.RESUELTO, g.CERRADO),
        ]  # fmt: skip
        negadas = [(g.RESUELTO, g.ABIERTO), (g.RESUELTO, g.ESPERA), (g.CERRADO, g.ABIERTO), (g.CERRADO, g.RESUELTO)]
        for de, a in permitidas:
            self.assertTrue(servicios.transicion_permitida(de, a), (de, a))
        for de, a in negadas:
            self.assertFalse(servicios.transicion_permitida(de, a), (de, a))

    def test_resolver_cerrar_y_lo_que_no_se_puede(self):
        t = self.ticket()
        t = servicios.cambiar_estado(t, self.e["proceso"], self.jefa)
        t = servicios.cambiar_estado(t, self.e["resuelto"], self.jefa)
        self.assertIsNotNone(t.resuelto_en)
        self.assertIsNotNone(t.segundos_resolucion)
        with self.assertRaisesMessage(ValidationError, "primero se reabre"):
            servicios.cambiar_estado(t, self.e["proceso"], self.jefa)
        t = servicios.cambiar_estado(t, self.e["cerrado"], self.jefa)
        self.assertIsNotNone(t.cerrado_en)
        self.assertIsNotNone(t.resuelto_en)
        with self.assertRaisesMessage(ValidationError, "primero se reabre"):
            servicios.cambiar_estado(t, self.e["resuelto"], self.jefa)
        with self.assertRaisesMessage(ValidationError, "reábrelo"):
            servicios.comentar(t, self.jefa, "Tarde")

    def test_estado_inactivo_y_reabrir_solo_lo_final(self):
        t = self.ticket()
        Estado.objects.filter(pk=self.e["proceso"].pk).update(activo=False)
        with self.assertRaisesMessage(ValidationError, "ya no está activo"):
            servicios.cambiar_estado(t, Estado.objects.get(pk=self.e["proceso"].pk), self.jefa)
        with self.assertRaisesMessage(ValidationError, "Solo se reabre"):
            servicios.reabrir(t, self.jefa)

    def test_reabrir_limpia_el_cierre_y_no_cuenta_lo_que_estuvo_final(self):
        t = self.ticket()
        t = servicios.cambiar_estado(t, self.e["resuelto"], self.jefa)
        vence = t.vence_resolucion
        Ticket.objects.filter(pk=t.pk).update(detenido_desde=timezone.now() - timedelta(hours=5))
        t = servicios.reabrir(t, self.jefa, motivo="Volvió a fallar")
        self.assertEqual(t.estado, self.e["abierto"])
        self.assertEqual((t.resuelto_en, t.segundos_resolucion, t.detenido_desde), (None, None, None))
        self.assertGreaterEqual(t.pausa_segundos, 5 * 3600)
        self.assertGreater(t.vence_resolucion, vence + timedelta(hours=4))
        self.assertIn("Volvió a fallar", [r.nota for r in historial(t)])
        with self.assertRaisesMessage(ValidationError, "no sea final"):
            otro = servicios.cambiar_estado(self.ticket(), self.e["cerrado"], self.jefa)
            servicios.reabrir(otro, self.jefa, estado=self.e["resuelto"])

    def test_el_grupo_de_un_estado_con_tickets_no_cambia(self):
        self.ticket()
        with self.assertRaisesMessage(ValidationError, "su grupo no cambia"):
            servicios.guardar_estado(self.jefa, {"grupo": "proceso"}, self.e["abierto"])
        nuevo = servicios.guardar_estado(self.jefa, {"nombre": "Triaje", "grupo": "abierto", "orden": 5})
        self.assertEqual(servicios.estado_inicial(), nuevo)


class PausaTests(Base):
    def en_espera_desde(self, t, horas):
        t = servicios.cambiar_estado(t, self.e["espera"], self.jefa)
        Ticket.objects.filter(pk=t.pk).update(detenido_desde=self.hace_horas(horas))
        return Ticket.objects.get(pk=t.pk)

    def test_la_espera_detiene_y_al_volver_recorre(self):
        t = self.ticket()
        original = t.vence_resolucion, t.vence_respuesta
        t = self.en_espera_desde(t, 3)
        self.assertTrue(t.reloj.detenido)
        t = servicios.cambiar_estado(t, self.e["proceso"], self.jefa)
        self.assertIsNone(t.detenido_desde)
        self.assertEqual(t.pausa_segundos, 3 * 3600)
        self.assertAlmostEqual((t.vence_resolucion - original[0]).total_seconds(), 3 * 3600, delta=1)
        self.assertAlmostEqual((t.vence_respuesta - original[1]).total_seconds(), 3 * 3600, delta=1)

    def test_en_pausa_no_vence(self):
        t = self.ticket()
        t = self.en_espera_desde(t, 1)
        Ticket.objects.filter(pk=t.pk).update(vence_respuesta=timezone.now() - timedelta(minutes=1))
        t.refresh_from_db()
        self.assertFalse(t.reloj.vencido)
        self.assertFalse(Ticket.objects.filter(reloj.q_cualquier_vencido()).exists())

    def test_lo_vencido_antes_de_pausar_no_se_recorre(self):
        t = self.ticket()
        vencio = self.hace_horas(10)
        Ticket.objects.filter(pk=t.pk).update(vence_respuesta=vencio)
        t.refresh_from_db()
        t = self.en_espera_desde(t, 2)
        self.assertTrue(t.reloj.respuesta_vencida)
        t = servicios.cambiar_estado(t, self.e["proceso"], self.jefa)
        self.assertEqual(t.vence_respuesta, vencio)

    def test_espera_a_resuelto_no_cuenta_la_pausa(self):
        t = self.ticket()
        Ticket.objects.filter(pk=t.pk).update(creado=self.hace_horas(10))
        t.refresh_from_db()
        t = self.en_espera_desde(t, 4)
        t = servicios.cambiar_estado(t, self.e["resuelto"], self.jefa)
        self.assertAlmostEqual(t.segundos_resolucion, 6 * 3600, delta=2)

    def test_cambiar_prioridad_recalcula_con_las_pausas(self):
        t = self.ticket()
        t = self.en_espera_desde(t, 2)
        t = servicios.cambiar_estado(t, self.e["proceso"], self.jefa)
        t = servicios.cambiar_prioridad(t, "urgente", self.jefa)
        pausa = timedelta(seconds=t.pausa_segundos)
        self.assertEqual(t.vence_respuesta, t.creado + timedelta(hours=1) + pausa)
        self.assertEqual(t.vence_resolucion, t.creado + timedelta(hours=8) + pausa)
        servicios.comentar(t, self.jefa, "Hola", publico=True)
        respuesta = Ticket.objects.get(pk=t.pk).vence_respuesta
        t = servicios.cambiar_prioridad(t, "baja", self.jefa)
        self.assertEqual(t.vence_respuesta, respuesta)
        self.assertEqual(t.vence_resolucion, t.creado + timedelta(hours=120) + pausa)

    def test_sql_y_python_dicen_lo_mismo(self):
        ahora = timezone.now()
        casos = [
            {"vence_respuesta": ahora - timedelta(hours=1)},
            {"vence_respuesta": ahora - timedelta(hours=1), "primera_respuesta": ahora},
            {"vence_resolucion": ahora - timedelta(hours=1), "vence_respuesta": ahora + timedelta(hours=1)},
            {"vence_respuesta": ahora + timedelta(hours=1), "vence_resolucion": ahora + timedelta(hours=2)},
            {"vence_respuesta": None, "vence_resolucion": None},
            {"vence_respuesta": ahora - timedelta(hours=1), "detenido_desde": ahora - timedelta(hours=2),
             "estado": self.e["espera"]},
            {"vence_respuesta": ahora - timedelta(hours=3), "detenido_desde": ahora - timedelta(hours=2),
             "estado": self.e["espera"]},
            {"vence_respuesta": ahora - timedelta(hours=3), "detenido_desde": ahora, "estado": self.e["resuelto"]},
            {"vence_resolucion": ahora - timedelta(hours=3), "detenido_desde": ahora, "estado": self.e["cerrado"]},
        ]  # fmt: skip
        for i, caso in enumerate(casos):
            t = self.ticket()
            Ticket.objects.filter(pk=t.pk).update(**caso)
            t = Ticket.objects.select_related("estado").get(pk=t.pk)
            with self.subTest(i):
                r = reloj.de_ticket(t, ahora)
                for tipo, python in (("respuesta", r.respuesta_vencida), ("resolucion", r.resolucion_vencida)):
                    sql = Ticket.objects.filter(reloj.q_vencido(tipo, ahora), pk=t.pk).exists()
                    self.assertEqual(sql, python, tipo)


class ComentariosTests(Base):
    def test_primera_respuesta_solo_con_publico_nuestro(self):
        t = self.ticket()
        servicios.comentar(t, self.jefa, "Nota interna")
        t.refresh_from_db()
        self.assertIsNone(t.primera_respuesta)
        servicios.comentar(t, self.jefa, "Sigue sin encender", publico=True, externo=True, autor_externo="Cliente")
        t.refresh_from_db()
        self.assertIsNone(t.primera_respuesta)
        servicios.comentar(t, self.jefa, "Ya lo revisamos", publico=True)
        t.refresh_from_db()
        primera, segundos = t.primera_respuesta, t.segundos_respuesta
        self.assertIsNotNone(primera)
        self.assertIsNotNone(segundos)
        self.assertFalse(t.reloj.respuesta_vencida)
        servicios.comentar(t, self.jefa, "Otra", publico=True)
        t.refresh_from_db()
        self.assertEqual(t.primera_respuesta, primera)

    def test_marca_de_contaminado(self):
        t = self.ticket()
        interno = servicios.comentar(t, self.jefa, "Nota")
        publico = servicios.comentar(t, self.jefa, "Hola", publico=True)
        externo = servicios.comentar(t, self.jefa, "Yo", publico=True, externo=True)
        self.assertEqual((interno.contaminado, publico.contaminado, externo.contaminado), (False, True, True))
        self.assertFalse(t.contaminado)
        self.assertTrue(servicios.crear(self.jefa, {"contacto": self.cliente, "asunto": "x"}, externo=True).contaminado)

    def test_lo_de_fuera_sigue_marcado_al_editar(self):
        t = servicios.crear(self.jefa, {"contacto": self.cliente, "asunto": "x"}, externo=True)
        t = servicios.editar(t, self.jefa, {"descripcion": "Corregida"})
        self.assertTrue(t.contaminado)

    def test_reglas(self):
        t = self.ticket()
        with self.assertRaisesMessage(ValidationError, "Escribe el comentario"):
            servicios.comentar(t, self.jefa, "   ")
        with self.assertRaisesMessage(ValidationError, "es público"):
            servicios.comentar(t, self.jefa, "Yo", externo=True)
        self.assertFalse(Comentario.objects.exists())


class VencidosTests(Base):
    def vencido(self, **campos):
        t = self.ticket(**campos)
        Ticket.objects.filter(pk=t.pk).update(vence_respuesta=self.hace_horas(1), vence_resolucion=self.hace_horas(1))
        return Ticket.objects.get(pk=t.pk)

    def eventos(self):
        return Evento.objects.filter(nombre="servicio.vencido")

    def test_una_sola_vez_por_ticket_y_vencimiento(self):
        t = self.vencido()
        self.assertEqual(servicios.publicar_vencidos()["publicados"], 2)
        self.assertEqual(servicios.publicar_vencidos()["publicados"], 0)
        self.assertEqual(sorted(e.datos["salida"]["tipo"] for e in self.eventos()), ["resolucion", "respuesta"])
        self.assertEqual({e.object_id for e in self.eventos()}, {str(t.pk)})
        self.assertEqual(AvisoVencimiento.objects.count(), 2)

    def test_el_comando_no_duplica_y_dry_run_no_publica(self):
        self.vencido()
        salida = StringIO()
        call_command("servicio_publicar_vencidos", "--dry-run", stdout=salida)
        self.assertIn("Publicaría: 2", salida.getvalue())
        self.assertFalse(self.eventos().exists())
        call_command("servicio_publicar_vencidos", stdout=StringIO())
        call_command("servicio_publicar_vencidos", stdout=StringIO())
        self.assertEqual(self.eventos().count(), 2)

    def test_la_carrera_la_para_la_restriccion(self):
        t = self.vencido()
        AvisoVencimiento.objects.create(ticket=t, tipo="respuesta", vence=t.vence_respuesta)
        tipo = servicios.ContentType.objects.get_for_model(Ticket)
        self.assertFalse(servicios._publicar_vencido(t, "respuesta", t.vence_respuesta, tipo))
        self.assertFalse(self.eventos().exists())

    def test_otro_vencimiento_se_vuelve_a_avisar(self):
        t = self.vencido()
        servicios.publicar_vencidos()
        Ticket.objects.filter(pk=t.pk).update(vence_resolucion=self.hace_horas(0.5))
        r = servicios.publicar_vencidos()
        self.assertEqual((r["resolucion"], r["respuesta"]), (1, 0))

    def test_pausar_lo_vencido_no_avisa_de_nuevo(self):
        t = self.vencido()
        servicios.publicar_vencidos()
        t = servicios.cambiar_estado(t, self.e["espera"], self.jefa)
        self.assertEqual(servicios.publicar_vencidos()["publicados"], 0)
        servicios.cambiar_estado(t, self.e["proceso"], self.jefa)
        self.assertEqual(servicios.publicar_vencidos()["publicados"], 0)

    def test_final_y_respondido_no_vencen(self):
        t = self.vencido()
        servicios.comentar(t, self.jefa, "Hola", publico=True)
        self.assertEqual(servicios.publicar_vencidos(), {"respuesta": 0, "resolucion": 1, "publicados": 1})
        otro = self.vencido()
        servicios.cambiar_estado(otro, self.e["resuelto"], self.jefa)
        self.assertEqual(servicios.publicar_vencidos()["publicados"], 0)

    def test_el_evento_no_lleva_texto(self):
        self.vencido(asunto="SECRETO", descripcion="SECRETO")
        servicios.publicar_vencidos()
        self.assertNotIn("SECRETO", str(self.eventos().first().datos))


class IndicadoresTests(Base):
    def test_caso_dorado(self):
        mes = periodo_mes(2026, 10)
        dentro = timezone.make_aware(datetime(2026, 10, 10, 9))
        fuera = timezone.make_aware(datetime(2026, 9, 10, 9))
        uno = self.ticket(creado=dentro)
        dos = self.ticket(creado=dentro)
        tres = self.ticket(creado=dentro)
        self.ticket(creado=fuera)
        Ticket.objects.filter(pk=uno.pk).update(
            estado=self.e["resuelto"], primera_respuesta=dentro + timedelta(hours=1), segundos_respuesta=3600,
            resuelto_en=dentro + timedelta(hours=10), segundos_resolucion=36000,
        )  # fmt: skip
        Ticket.objects.filter(pk=dos.pk).update(
            estado=self.e["resuelto"], primera_respuesta=dentro + timedelta(hours=2), segundos_respuesta=7200,
            resuelto_en=dentro + timedelta(hours=20), segundos_resolucion=72000,
        )  # fmt: skip
        Ticket.objects.filter(pk=tres.pk).update(vence_resolucion=timezone.now() - timedelta(hours=1))
        r = indicadores.resumen(Ticket.objects.all(), mes)
        # La cola viva: «tres» y el creado fuera del periodo, los dos ya vencidos por su política. El flujo, solo el periodo.
        self.assertEqual((r.creados, r.abiertos, r.vencidos, r.resueltos), (3, 2, 2, 2))
        self.assertEqual(r.horas_primera_respuesta, Decimal("1.50"))
        self.assertEqual(r.horas_resolucion, Decimal("15.00"))

    def test_la_cola_viva_no_depende_de_la_fecha_de_creacion(self):
        viejo = self.ticket(creado=timezone.make_aware(datetime(2020, 1, 10, 9)))
        Ticket.objects.filter(pk=viejo.pk).update(vence_resolucion=timezone.now() - timedelta(hours=1))
        al_dia = self.ticket(creado=timezone.make_aware(datetime(2020, 1, 10, 9)))
        Ticket.objects.filter(pk=al_dia.pk).update(vence_respuesta=None, vence_resolucion=None)
        cerrado = self.ticket(creado=timezone.make_aware(datetime(2020, 1, 10, 9)))
        Ticket.objects.filter(pk=cerrado.pk).update(
            estado=self.e["cerrado"], vence_resolucion=timezone.now() - timedelta(hours=1)
        )
        for mes in (periodo_mes(2020, 1), periodo_mes(2026, 10)):
            r = indicadores.resumen(Ticket.objects.all(), mes)
            self.assertEqual((r.abiertos, r.vencidos), (2, 1))
        self.assertEqual(indicadores.resumen(Ticket.objects.all(), periodo_mes(2026, 10)).creados, 0)
        self.assertEqual(indicadores.resumen(Ticket.objects.all(), periodo_mes(2020, 1)).creados, 3)

    def test_sin_datos(self):
        r = indicadores.resumen(Ticket.objects.all(), periodo_mes(2020, 1))
        self.assertEqual((r.creados, r.horas_primera_respuesta, r.horas_resolucion), (0, None, None))
