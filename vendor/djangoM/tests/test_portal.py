"""djangom.portal: el recorrido de un cliente y del personal. La seguridad está en test_portal_seguridad.py.

Origen: fina (invitación, contraseña, revisión de documentos) y coebsa (solicitudes con estado).
"""

from decimal import Decimal

from django.core import checks, mail
from django.core.exceptions import ImproperlyConfigured, ValidationError
from django.test import override_settings
from django.utils import timezone

from djangom.acciones.models import Ejecucion
from djangom.pagos import servicios as pagos
from djangom.portal import referencia, servicios
from djangom.portal.apps import revisar_cookie, revisar_produccion
from djangom.portal.models import Acceso, CuentaPortal, EventoAcceso, RevisionDocumento, Solicitud
from djangom.ventas.models import Venta
from tests.portal_base import AJUSTES, Base, enlace_de, pdf


class RecorridoTests(Base):
    def test_invitacion_contrasena_y_entrada(self):
        self.client.force_login(self.ana)
        with self.captureOnCommitCallbacks(execute=True):
            respuesta = self.client.post("/crm/portal/invitar/", {"contacto": self.contacto_a.pk, "correo": "Nueva@Cliente.test",
                                                                  "nombre": "Nueva"})  # fmt: skip
        self.assertEqual(respuesta.status_code, 302)
        cuenta = CuentaPortal.objects.get(correo="nueva@cliente.test")
        self.assertEqual((cuenta.contacto, cuenta.invitada_por, cuenta.pendiente), (self.contacto_a, self.ana, True))
        self.assertIn("/portal/enlace/", mail.outbox[-1].body)
        self.client.logout()
        url = enlace_de(mail.outbox[-1])
        self.client.post(url, {"contrasena": "clave-del-cliente", "confirmar": "clave-del-cliente"})
        self.entrar("nueva@cliente.test", "clave-del-cliente")
        self.assertContains(self.client.get("/portal/"), "Nueva")
        eventos = list(Acceso.objects.filter(cuenta=cuenta).order_by("pk").values_list("evento", flat=True))
        self.assertEqual(eventos, [EventoAcceso.ENLACE_USADO, EventoAcceso.ENTRADA])

    def test_la_marca_no_sale_escapada_en_el_correo(self):
        with override_settings(DJANGOM={**AJUSTES, "PORTAL_MARCA": "Pérez & Hijos"}), self.captureOnCommitCallbacks(execute=True):
            servicios.invitar(self.contacto_a, "n@cliente.test", self.ana)
        self.assertIn("Pérez & Hijos", mail.outbox[-1].body)
        self.assertIn("Pérez & Hijos", mail.outbox[-1].subject)

    def test_correo_repetido_o_invalido(self):
        for correo in ("a@cliente.test", "no-es-correo"):
            with self.subTest(correo=correo), self.assertRaises(ValidationError):
                servicios.invitar(self.contacto_b, correo, self.ana)

    def test_contrasena_distinta_en_los_dos_campos(self):
        with self.captureOnCommitCallbacks(execute=True):
            servicios.invitar(self.contacto_a, "n@cliente.test", self.ana)
        url = enlace_de(mail.outbox[-1])
        respuesta = self.client.post(url, {"contrasena": "clave-del-cliente", "confirmar": "otra-clave-del-cliente"})
        self.assertEqual(respuesta.status_code, 422)

    def test_validadores_del_proyecto(self):
        validadores = [{"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"}]
        with self.captureOnCommitCallbacks(execute=True):
            servicios.invitar(self.contacto_a, "persona-nueva@cliente.test", self.ana)
        url = enlace_de(mail.outbox[-1])
        with override_settings(AUTH_PASSWORD_VALIDATORS=validadores):
            respuesta = self.client.post(url, {"contrasena": "persona-nueva@cliente.test", "confirmar": "persona-nueva@cliente.test"})
        self.assertEqual(respuesta.status_code, 422)

    def test_inicio_lista_solo_lo_registrado(self):
        self.entrar()
        respuesta = self.client.get("/portal/")
        for nombre in ("Ventas", "Estado de cuenta", "Documentos", "Solicitudes"):
            self.assertContains(respuesta, nombre)


class VentasYCuentaTests(Base):
    def _pedido(self, total):
        Venta.objects.filter(pk=self.venta_a.pk).update(total=total, aceptada_el=timezone.now(), folio_pedido="PED-A")
        return Venta.objects.get(pk=self.venta_a.pk)

    def test_lista_detalle_y_saldo_salen_de_pagos(self):
        venta = self._pedido(Decimal("1160.00"))
        pagos.registrar_cobro(self.contacto_a, Decimal("160.00"), documentos=[(venta, Decimal("160.00"))], usuario=self.ana)
        self.entrar()
        lista = self.client.get("/portal/ver/ventas/")
        self.assertContains(lista, "1,160.00")
        self.assertContains(lista, "1,000.00")
        detalle = self.client.get(f"/portal/ver/ventas/{self.venta_a.pk}/")
        self.assertContains(detalle, "1,000.00")
        self.assertContains(detalle, "factura-a.pdf")

    def test_estado_de_cuenta(self):
        self._pedido(Decimal("500.00"))
        Venta.objects.filter(pk=self.venta_b.pk).update(total=Decimal("777.00"), aceptada_el=timezone.now())
        self.entrar()
        respuesta = self.client.get("/portal/ver/estado_cuenta/")
        self.assertContains(respuesta, "500.00")
        self.assertNotContains(respuesta, "777.00")

    def test_periodo_por_mes(self):
        self.entrar()
        self.assertContains(self.client.get(f"/portal/ver/ventas/?mes={self.venta_a.fecha:%Y-%m}"), "COT-A")
        self.assertNotContains(self.client.get("/portal/ver/ventas/?mes=2001-01"), "COT-A")

    def test_detalle_sin_archivos_ajenos(self):
        self.entrar()
        self.assertNotContains(self.client.get(f"/portal/ver/ventas/{self.venta_a.pk}/"), "factura-b.pdf")


class DocumentosTests(Base):
    def test_pedir_subir_revisar_y_ver_el_estado(self):
        self.entrar()
        self.assertContains(self.client.get("/portal/documentos/"), "Comprobante")
        self.assertContains(self.client.get("/portal/documentos/"), "Pendiente")
        self.client.post("/portal/documentos/subir/", {"tipo": self.tipo.pk, "archivo": pdf("mio.pdf")})
        revision = RevisionDocumento.objects.get()
        self.assertContains(self.client.get("/portal/documentos/"), "Recibido")

        personal = self.client_class()
        personal.force_login(self.ana)
        self.assertContains(personal.get("/crm/portal/documentos/"), "mio.pdf")
        personal.post(f"/crm/portal/documentos/{revision.pk}/revisar/", {"estatus": "rechazado", "motivo": "Ilegible"})
        respuesta = self.client.get("/portal/documentos/")
        self.assertContains(respuesta, "Rechazado")
        self.assertContains(respuesta, "Ilegible")

        self.client.post("/portal/documentos/subir/", {"tipo": self.tipo.pk, "archivo": pdf("mio2.pdf")})
        respuesta = self.client.get("/portal/documentos/")
        self.assertContains(respuesta, "mio2.pdf")
        self.assertContains(respuesta, "Recibido")
        self.assertNotContains(respuesta, "Ilegible")

    def test_no_muestra_las_revisiones_de_otro(self):
        self.entrar()
        self.client.post("/portal/documentos/subir/", {"tipo": self.tipo.pk, "archivo": pdf("de-a.pdf")})
        self.client.post("/portal/salir/")
        self.entrar("b@cliente.test")
        self.assertNotContains(self.client.get("/portal/documentos/"), "de-a.pdf")

    def test_el_personal_publica_un_archivo_del_contacto(self):
        from djangom.adjuntos import servicios as adjuntos

        archivo = adjuntos.subir(self.contacto_a, pdf("contrato.pdf"), self.ana)
        self.entrar()
        self.assertNotContains(self.client.get("/portal/documentos/"), "contrato.pdf")
        personal = self.client_class()
        personal.force_login(self.ana)
        personal.post(f"/crm/portal/adjuntos/{archivo.pk}/visible/", {"cuenta": self.a.pk, "visible": "1"})
        self.assertContains(self.client.get("/portal/documentos/"), "contrato.pdf")
        self.assertEqual(self.client.get(f"/portal/archivos/{archivo.pk}/").status_code, 200)
        personal.post(f"/crm/portal/adjuntos/{archivo.pk}/visible/", {"cuenta": self.a.pk, "visible": "0"})
        self.assertEqual(self.client.get(f"/portal/archivos/{archivo.pk}/").status_code, 404)


class SolicitudesTests(Base):
    def test_pedir_atender_y_ver_la_respuesta(self):
        self.entrar()
        self.assertEqual(self.client.post("/portal/solicitudes/", {"asunto": "Necesito factura", "detalle": "De marzo"}).status_code, 302)
        solicitud = Solicitud.objects.get()
        self.assertContains(self.client.get("/portal/solicitudes/"), "Recibida")

        personal = self.client_class()
        personal.force_login(self.ana)
        self.assertContains(personal.get("/crm/portal/solicitudes/"), "Necesito factura")
        self.assertContains(personal.get(f"/crm/portal/solicitudes/{solicitud.pk}/"), "De marzo")
        personal.post(f"/crm/portal/solicitudes/{solicitud.pk}/atender/", {"estado": "atendida", "respuesta": "Ya la mandamos"})

        detalle = self.client.get(f"/portal/ver/solicitudes/{solicitud.pk}/")
        self.assertContains(detalle, "Atendida")
        self.assertContains(detalle, "Ya la mandamos")
        ejecucion = Ejecucion.objects.get(accion="portal.solicitud_creada")
        self.assertEqual(ejecucion.datos, {"cuenta": self.a.pk})

    def test_sin_asunto(self):
        self.entrar()
        self.assertEqual(self.client.post("/portal/solicitudes/", {"asunto": "   "}).status_code, 422)
        self.assertFalse(Solicitud.objects.exists())

    def test_texto_enorme_no_entra(self):
        self.entrar()
        self.assertEqual(self.client.post("/portal/solicitudes/", {"asunto": "x", "detalle": "y" * 5001}).status_code, 422)


class PantallasDelPersonalTests(Base):
    def test_permisos(self):
        self.client.force_login(self.nora)
        self.assertEqual(self.client.get("/crm/portal/").status_code, 403)
        self.client.force_login(self.lalo)
        self.assertEqual(self.client.get("/crm/portal/").status_code, 200)
        self.assertEqual(self.client.post(f"/crm/portal/cuentas/{self.a.pk}/revocar/").status_code, 403)

    def test_visible_con_cuenta_mal_formada_es_404(self):
        self.client.force_login(self.ana)
        respuesta = self.client.post(f"/crm/portal/adjuntos/{self.archivo_a.pk}/visible/", {"cuenta": "abc", "visible": "1"})
        self.assertEqual(respuesta.status_code, 404)

    def test_ficha_revocar_y_reactivar(self):
        self.client.force_login(self.ana)
        self.assertContains(self.client.get(f"/crm/portal/cuentas/{self.a.pk}/"), "a@cliente.test")
        self.client.post(f"/crm/portal/cuentas/{self.a.pk}/revocar/")
        self.assertContains(self.client.get("/crm/portal/?estado=revocadas"), "a@cliente.test")
        self.assertNotContains(self.client.get("/crm/portal/?estado=activas"), "a@cliente.test")
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(f"/crm/portal/cuentas/{self.a.pk}/reactivar/")
        self.a.refresh_from_db()
        self.assertEqual((self.a.activa, self.a.pendiente), (True, True))


class ConfiguracionTests(Base):
    def test_recurso_desconocido_truena(self):
        with self.assertRaises(ImproperlyConfigured):
            referencia.activar("no-existe")

    def test_activar_dos_veces_no_truena(self):
        referencia.activar("ventas")

    def test_sin_url_base_la_invitacion_no_sale_con_el_host(self):
        ajustes = {k: v for k, v in AJUSTES.items() if k != "PORTAL_URL_BASE"}
        with override_settings(DJANGOM=ajustes), self.assertRaises(ImproperlyConfigured):
            with self.captureOnCommitCallbacks(execute=True):
                servicios.invitar(self.contacto_a, "n@cliente.test", self.ana)

    def test_cookie_que_choca_con_la_sesion(self):
        ajustes = {**AJUSTES, "PORTAL_COOKIE": "sessionid", "PORTAL_COOKIE_SEGURA": False}
        with override_settings(DJANGOM=ajustes):
            self.assertEqual([e.id for e in revisar_cookie(None)], ["djangom_portal.E001"])
        with override_settings(DJANGOM={**AJUSTES, "PORTAL_COOKIE_SAMESITE": "None"}):
            self.assertEqual([e.id for e in revisar_cookie(None)], ["djangom_portal.E002"])

    def test_avisos_de_produccion(self):
        with override_settings(DJANGOM={**AJUSTES, "PORTAL_COOKIE_SEGURA": False}, CSRF_COOKIE_SECURE=False):
            ids = [a.id for a in revisar_produccion(None)]
        self.assertEqual(ids, ["djangom_portal.W001", "djangom_portal.W003"])
        self.assertTrue(all(isinstance(a, checks.Warning) for a in revisar_produccion(None)))
