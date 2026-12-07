"""djangom.servicio, pantallas de referencia: 404 de lo ajeno, comentario interno, tablero, ficha del contacto y adjuntos."""

import base64

from django.test import override_settings
from django.urls import reverse

from djangom import acciones
from djangom.adjuntos.models import Adjunto
from djangom.servicio import servicios
from djangom.servicio.models import Ticket
from tests.servicio_base import Base


def url(nombre, *args):
    return reverse(f"djangom_servicio:{nombre}", args=args)


class PantallasTests(Base):
    def test_lista_filtra_y_pagina(self):
        self.client.force_login(self.jefa)
        self.ticket(asunto="Pantalla rota")
        self.ticket(asunto="No enciende")
        r = self.client.get(url("lista"), {"q": "pantalla"})
        self.assertContains(r, "Pantalla rota")
        self.assertNotContains(r, "No enciende")
        self.assertContains(self.client.get(url("lista"), {"periodo": "este_mes"}), "No enciende")

    def test_alta_por_formulario_y_errores(self):
        self.client.force_login(self.jefa)
        r = self.client.get(url("nuevo"))
        self.assertEqual(r.status_code, 200)
        r = self.client.post(url("nuevo"), {"contacto": self.cliente.pk, "asunto": "", "prioridad": "media"})
        self.assertEqual(r.status_code, 422)
        r = self.client.post(
            url("nuevo"), {"contacto": self.cliente.pk, "asunto": "Nuevo", "prioridad": "alta", "descripcion": "D"}
        )
        t = Ticket.objects.get(asunto="Nuevo")
        self.assertRedirects(r, url("detalle", t.pk), fetch_redirect_response=False)
        self.assertFalse(t.contaminado)

    def test_editar(self):
        self.client.force_login(self.jefa)
        t = self.ticket()
        self.assertEqual(self.client.get(url("editar", t.pk)).status_code, 200)
        self.client.post(url("editar", t.pk), {"asunto": "Otro", "descripcion": "D"})
        t.refresh_from_db()
        self.assertEqual((t.asunto, t.descripcion), ("Otro", "D"))

    def test_acciones_del_detalle(self):
        self.client.force_login(self.jefa)
        t = self.ticket()
        self.client.post(url("comentar", t.pk), {"texto": "Hola", "publico": "on"})
        self.client.post(url("asignar", t.pk), {"asignado": self.beto.pk})
        self.client.post(url("prioridad", t.pk), {"prioridad": "alta"})
        self.client.post(url("estado", t.pk), {"estado": self.e["resuelto"].pk})
        t.refresh_from_db()
        self.assertIsNotNone(t.primera_respuesta)
        self.assertEqual((t.asignado, t.prioridad, t.estado), (self.beto, "alta", self.e["resuelto"]))
        r = self.client.post(url("estado", t.pk), {"estado": self.e["abierto"].pk}, follow=True)
        self.assertContains(r, "primero se reabre")
        self.client.post(url("reabrir", t.pk), {"motivo": "Falló"})
        t.refresh_from_db()
        self.assertEqual(t.estado, self.e["abierto"])

    def test_indicadores_y_exportar(self):
        self.client.force_login(self.jefa)
        self.ticket()
        r = self.client.get(url("indicadores"), {"periodo": "este_mes"})
        self.assertContains(r, "Tiempo medio de primera respuesta")
        self.assertContains(r, "Cola viva hoy")
        self.assertContains(r, "Flujo del periodo")
        r = self.client.get(url("exportar"))
        self.assertEqual(r.status_code, 200)
        self.assertIn("spreadsheet", r["Content-Type"])


class AlcanceTests(Base):
    def test_lo_ajeno_da_404_en_cada_ruta(self):
        ajeno = self.ticket(asignado=self.carla)
        self.client.force_login(self.beto)
        self.assertEqual(self.client.get(url("detalle", ajeno.pk)).status_code, 404)
        self.assertEqual(self.client.get(url("editar", ajeno.pk)).status_code, 404)
        for ruta, datos in (
            ("comentar", {"texto": "x"}), ("asignar", {"asignado": self.beto.pk}), ("prioridad", {"prioridad": "alta"}),
            ("estado", {"estado": self.e["proceso"].pk}), ("reabrir", {}),
        ):  # fmt: skip
            with self.subTest(ruta):
                self.assertEqual(self.client.post(url(ruta, ajeno.pk), datos).status_code, 404)
        self.assertNotContains(self.client.get(url("lista")), ajeno.folio)
        self.assertNotContains(self.client.get(url("tablero")), ajeno.folio)

    def test_sin_rol_y_lector_no_escribe(self):
        t = self.ticket(asignado=self.lector)
        self.client.force_login(self.sin_rol)
        self.assertEqual(self.client.get(url("lista")).status_code, 403)
        self.client.force_login(self.lector)
        self.assertEqual(self.client.get(url("detalle", t.pk)).status_code, 200)
        self.assertEqual(self.client.post(url("comentar", t.pk), {"texto": "x"}).status_code, 403)

    def test_quien_lo_pasa_a_otro_vuelve_a_la_lista(self):
        t = self.ticket(asignado=self.beto)
        self.client.force_login(self.beto)
        r = self.client.post(url("asignar", t.pk), {"asignado": self.carla.pk})
        self.assertRedirects(r, url("lista"), fetch_redirect_response=False)


class ComentariosTests(Base):
    def test_el_lector_no_ve_lo_interno_en_el_detalle(self):
        t = self.ticket(asignado=self.lector)
        servicios.comentar(t, self.jefa, "NOTA-INTERNA")
        servicios.comentar(t, self.jefa, "Respuesta pública", publico=True)
        self.client.force_login(self.lector)
        r = self.client.get(url("detalle", t.pk))
        self.assertContains(r, "Respuesta pública")
        self.assertNotContains(r, "NOTA-INTERNA")
        self.client.force_login(self.jefa)
        self.assertContains(self.client.get(url("detalle", t.pk)), "NOTA-INTERNA")

    def test_el_html_se_escapa(self):
        t = self.ticket(asunto="<script>a</script>", asignado=self.lector)
        servicios.comentar(t, self.jefa, "<script>b</script>", publico=True)
        self.client.force_login(self.lector)
        r = self.client.get(url("detalle", t.pk))
        self.assertNotContains(r, "<script>a</script>")
        self.assertNotContains(r, "<script>b</script>")


class TableroTests(Base):
    FETCH = {"HTTP_X_REQUESTED_WITH": "XMLHttpRequest", "HTTP_ACCEPT": "application/json"}

    def mover(self, t, estado, desde=None):
        datos = {"objeto": t.pk, "columna": estado.pk}
        if desde:
            datos["desde"] = desde.pk
        return self.client.post(url("tablero_mover"), datos, **self.FETCH)

    def test_columnas_y_mover_detiene_el_reloj(self):
        self.client.force_login(self.jefa)
        t = self.ticket()
        r = self.client.get(url("tablero"))
        self.assertContains(r, t.folio)
        for estado in self.e.values():
            self.assertContains(r, estado.nombre)
        self.assertEqual(self.mover(t, self.e["espera"]).status_code, 200)
        t.refresh_from_db()
        self.assertEqual(t.estado, self.e["espera"])
        self.assertIsNotNone(t.detenido_desde)

    def test_soltar_un_final_en_un_vivo_lo_reabre(self):
        self.client.force_login(self.jefa)
        t = servicios.cambiar_estado(self.ticket(), self.e["cerrado"], self.jefa)
        self.assertEqual(self.mover(t, self.e["proceso"]).status_code, 200)
        t.refresh_from_db()
        self.assertEqual((t.estado, t.cerrado_en), (self.e["proceso"], None))

    def test_lo_negado_vuelve_como_error(self):
        self.client.force_login(self.jefa)
        t = servicios.cambiar_estado(self.ticket(), self.e["cerrado"], self.jefa)
        r = self.mover(t, self.e["resuelto"])
        self.assertGreaterEqual(r.status_code, 400)
        t.refresh_from_db()
        self.assertEqual(t.estado, self.e["cerrado"])

    def test_lo_ajeno_da_404(self):
        ajeno = self.ticket(asignado=self.carla)
        self.client.force_login(self.beto)
        self.assertEqual(self.mover(ajeno, self.e["proceso"]).status_code, 404)

    def test_lector_no_mueve(self):
        t = self.ticket(asignado=self.lector)
        self.client.force_login(self.lector)
        self.assertEqual(self.mover(t, self.e["proceso"]).status_code, 403)


class FichaTests(Base):
    def test_seccion_en_el_contacto_con_alcance(self):
        suyo = self.ticket(asignado=self.beto)
        ajeno = self.ticket(asignado=self.carla)
        self.ticket(contacto=self.otro_cliente, asignado=self.beto, asunto="De otro cliente")
        self.client.force_login(self.beto)
        ruta = reverse("djangom_contactos:detalle", args=[self.cliente.pk])
        r = self.client.get(ruta, {"pestana": "servicio"})
        self.assertContains(r, suyo.folio)
        self.assertNotContains(r, ajeno.folio)
        self.assertNotContains(r, "De otro cliente")
        self.assertContains(r, f"{url('nuevo')}?contacto={self.cliente.pk}")

    def test_alta_desde_la_ficha(self):
        self.client.force_login(self.jefa)
        r = self.client.get(url("nuevo"), {"contacto": self.cliente.pk})
        self.assertContains(r, f'value="{self.cliente.pk}"')


@override_settings(
    STORAGES={
        "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
        "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
    }
)
class AdjuntosTests(Base):
    def test_panel_en_el_detalle(self):
        self.client.force_login(self.jefa)
        t = self.ticket()
        self.assertContains(self.client.get(url("detalle", t.pk)), "adjuntos.js")

    def test_adjuntar_respeta_el_alcance(self):
        suyo = self.ticket(asignado=self.beto)
        ajeno = self.ticket(asignado=self.carla)
        archivo = {"nombre": "nota.txt", "contenido": base64.b64encode(b"hola").decode()}
        datos = {"objeto": f"djangom_servicio.ticket:{suyo.pk}", "archivos": [archivo]}
        acciones.ejecutar("adjuntos.subir_varios", self.beto, datos, via="mcp")
        self.assertEqual(Adjunto.objects.filter(object_id=str(suyo.pk)).count(), 1)
        ajeno_ref = f"djangom_servicio.ticket:{ajeno.pk}"
        with self.assertRaises(acciones.NoEncontrado):
            acciones.ejecutar("adjuntos.subir_varios", self.beto, {**datos, "objeto": ajeno_ref}, via="mcp")
