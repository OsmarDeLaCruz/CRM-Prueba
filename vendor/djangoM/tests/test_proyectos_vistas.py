"""Pantallas de referencia de djangom.proyectos: permisos, 404 de lo ajeno, escritura, exportar y sección del contacto."""

import io
from datetime import date

from django.urls import reverse
from openpyxl import load_workbook

from djangom.auditoria import historial
from djangom.contactos.secciones import secciones
from djangom.proyectos import servicios
from djangom.proyectos.models import PaqueteHoras, Proyecto, RegistroHoras
from tests.proyectos_base import Base, h


def url(nombre, *args):
    return reverse(f"djangom_proyectos:{nombre}", args=args)


class Vistas(Base):
    def setUp(self):
        self.client.force_login(self.beto)

    def test_listado_con_saldo_y_sin_lo_ajeno(self):
        self.paquete(horas="10")
        self.horas(horas="8")
        r = self.client.get(url("lista"))
        self.assertContains(r, "Proyecto Norte")
        self.assertContains(r, "Por agotarse")
        self.assertNotContains(r, "Proyecto Sur")

    def test_sin_permiso_y_ajeno(self):
        self.client.force_login(self.sin_rol)
        self.assertEqual(self.client.get(url("lista")).status_code, 403)
        self.client.force_login(self.beto)
        r_sur = self.horas(self.p_sur, self.dani)
        paquete = self.paquete(self.p_sur)
        self.assertEqual(self.client.get(url("detalle", self.p_sur.pk)).status_code, 404)
        self.assertEqual(self.client.get(url("editar", self.p_sur.pk)).status_code, 404)
        self.assertEqual(self.client.get(url("horas_corregir", r_sur.pk)).status_code, 404)
        self.assertEqual(self.client.post(url("horas_anular", r_sur.pk), {"motivo": "x"}).status_code, 404)
        self.assertEqual(self.client.post(url("estado", self.p_sur.pk), {"estado": "cerrado"}).status_code, 404)
        self.assertEqual(self.client.get(url("paquete_editar", paquete.pk)).status_code, 403)

    def test_detalle_pinta_saldo_paquetes_y_tareas(self):
        self.paquete(horas="10")
        self.horas(usuario=self.carla, horas="2", descripcion="De Carla")
        self.horas(usuario=self.beto, horas="1", descripcion="De Beto")
        r = self.client.get(url("detalle", self.p_norte.pk))
        self.assertContains(r, "3.00 h")
        self.assertContains(r, "De Carla")
        self.assertContains(r, "Tareas")
        self.assertNotContains(r, "Agregar paquete")
        self.client.force_login(self.carla)
        r = self.client.get(url("detalle", self.p_norte.pk))
        self.assertContains(r, "3.00 h")
        self.assertContains(r, "De Carla")
        self.assertNotContains(r, "De Beto")
        self.assertNotContains(r, url("editar", self.p_norte.pk))

    def test_alta_de_proyecto_y_miembro_no_edita(self):
        r = self.client.post(url("nuevo"), {"contacto": self.sur.pk, "nombre": "Alta", "responsable": self.beto.pk})
        p = Proyecto.objects.get(nombre="Alta")
        self.assertRedirects(r, p.get_absolute_url(), fetch_redirect_response=False)
        self.client.force_login(self.carla)
        self.client.post(url("editar", self.p_norte.pk), {"contacto": self.norte.pk, "nombre": "No debe"})
        self.p_norte.refresh_from_db()
        self.assertEqual(self.p_norte.nombre, "Proyecto Norte")

    def test_form_de_contacto_fijo_y_ajeno(self):
        r = self.client.get(url("nuevo") + f"?contacto={self.norte.pk}")
        self.assertContains(r, f'type="hidden" name="contacto" value="{self.norte.pk}"')

    def test_registrar_horas_y_rechazar_cero(self):
        datos = {"proyecto": self.p_norte.pk, "fecha": str(self.hoy), "horas": "1.5", "facturable": "on"}
        r = self.client.post(url("horas_nuevas"), datos)
        self.assertRedirects(r, self.p_norte.get_absolute_url(), fetch_redirect_response=False)
        self.assertEqual(RegistroHoras.objects.get().horas, h("1.5"))
        for malo in ("0", "-1"):
            r = self.client.post(url("horas_nuevas"), {**datos, "horas": malo})
            self.assertEqual(r.status_code, 422)
            self.assertTrue(r.context["form"].errors["horas"])
        self.assertEqual(RegistroHoras.objects.count(), 1)

    def test_proyecto_ajeno_no_se_ofrece_ni_se_acepta(self):
        r = self.client.post(url("horas_nuevas"), {"proyecto": self.p_sur.pk, "fecha": str(self.hoy), "horas": "1"})
        self.assertEqual(r.status_code, 422)
        self.assertFalse(RegistroHoras.objects.exists())

    def test_persona_solo_para_quien_carga_a_otros(self):
        self.assertIn("persona", self.client.get(url("horas_nuevas")).context["form"].fields)
        self.client.force_login(self.carla)
        self.assertNotIn("persona", self.client.get(url("horas_nuevas")).context["form"].fields)

    def test_corregir_deja_bitacora_y_anular_no_borra(self):
        r_horas = self.horas(horas="1")
        self.assertContains(self.client.get(url("horas_corregir", r_horas.pk)), "Anular estas horas")
        datos = {"proyecto": self.p_norte.pk, "fecha": str(self.hoy), "horas": "2", "facturable": "on", "motivo": "Eran dos"}
        self.client.post(url("horas_corregir", r_horas.pk), datos)
        r_horas.refresh_from_db()
        self.assertEqual(r_horas.horas, h("2"))
        self.assertEqual(historial(r_horas).first().nota, "Eran dos")
        sin_motivo = self.client.post(url("horas_corregir", r_horas.pk), {**datos, "motivo": "", "horas": "3"})
        self.assertEqual(sin_motivo.status_code, 422)
        self.client.post(url("horas_anular", r_horas.pk), {"motivo": "Duplicada"})
        self.assertTrue(RegistroHoras.objects.get(pk=r_horas.pk).anulado)

    def test_paquetes_de_quien_administra(self):
        datos = {"horas": "40", "inicio": "2026-01-01", "vence": "", "notas": "Primera"}
        self.assertEqual(self.client.post(url("paquete_nuevo", self.p_norte.pk), datos).status_code, 403)
        self.client.force_login(self.jefa)
        self.client.post(url("paquete_nuevo", self.p_norte.pk), datos)
        paquete = PaqueteHoras.objects.get()
        self.assertEqual(paquete.horas, h("40"))
        self.client.post(url("paquete_editar", paquete.pk), {**datos, "horas": "50"})
        paquete.refresh_from_db()
        self.assertEqual(paquete.horas, h("50"))
        self.assertEqual(self.client.post(url("paquete_nuevo", self.p_norte.pk), {**datos, "horas": "0"}).status_code, 422)
        self.assertContains(self.client.get(url("detalle", self.p_norte.pk)), "Cancelar paquete")
        self.client.post(url("paquete_cancelar", paquete.pk), {"motivo": "Se fue"})
        paquete.refresh_from_db()
        self.assertFalse(paquete.activo)

    def test_estado_por_boton(self):
        self.client.post(url("estado", self.p_norte.pk), {"estado": "cerrado"})
        self.p_norte.refresh_from_db()
        self.assertTrue(self.p_norte.cerrado)
        self.assertNotContains(self.client.get(url("detalle", self.p_norte.pk)), "Registrar horas")

    def test_horas_filtra_por_mes_rango_y_suma(self):
        self.horas(usuario=self.beto, horas="2", fecha=date(2026, 1, 31), descripcion="TrabajoUno")
        self.horas(usuario=self.carla, horas="3", fecha=date(2026, 2, 1), descripcion="TrabajoDos")
        r = self.client.get(url("horas"), {"periodo": "mes", "mes": "2026-01"})
        self.assertContains(r, "TrabajoUno")
        self.assertNotContains(r, "TrabajoDos")
        r = self.client.get(url("horas"), {"periodo": "rango", "desde": "2026-01-31", "hasta": "2026-02-01", "agrupar": "persona"})
        self.assertEqual({f["texto"]: f["horas"] for f in r.context["agrupados"]}, {"Beto Uno": h("2"), "Carla Dos": h("3")})

    def test_exportar_respeta_filtros_y_alcance(self):
        self.horas(usuario=self.beto, horas="2", fecha=date(2026, 1, 31))
        self.horas(usuario=self.carla, horas="3", fecha=date(2026, 1, 15))
        self.horas(usuario=self.beto, horas="9", fecha=date(2026, 2, 1))
        self.client.force_login(self.carla)
        r = self.client.get(url("horas_exportar"), {"periodo": "mes", "mes": "2026-01"})
        self.assertEqual(r.status_code, 200)
        self.assertIn(".xlsx", r["Content-Disposition"])
        hoja = load_workbook(io.BytesIO(r.content)).worksheets[0]
        filas = [[c.value for c in f] for f in hoja.iter_rows()]
        datos = [f for f in filas if f[3] in ("Carla Dos", "Beto Uno")]
        self.assertEqual([(f[3], float(f[4])) for f in datos], [("Carla Dos", 3.0)])

    def test_seccion_en_la_ficha_del_contacto(self):
        self.assertIn("proyectos", [s.clave for s in secciones()])
        self.paquete(horas="10")
        self.client.force_login(self.jefa)
        r = self.client.get(reverse("djangom_contactos:detalle", args=[self.norte.pk]), {"pestana": "proyectos"})
        self.assertContains(r, "Proyecto Norte")
        self.assertContains(r, "10.00 h")

    def test_seccion_solo_con_lo_visible(self):
        otro = servicios.crear_proyecto(self.jefa, self.norte, "Otro de Norte", responsable=self.dani)
        self.client.force_login(self.carla)
        r = self.client.get(reverse("djangom_contactos:detalle", args=[self.norte.pk]), {"pestana": "proyectos"})
        self.assertContains(r, "Proyecto Norte")
        self.assertNotContains(r, otro.nombre)
