"""djangom.portal, seguridad: superficie pública; estas pruebas son el contrato del módulo.

Origen: portal/tests/test_seguridad.py de fina (acceso cruzado en cada URL, CRM cerrado al cliente, cuentas desactivadas,
enlaces de un solo uso). Nuevas: sesión separada de django.contrib.auth, negado por defecto, proyección de campos, tasa
por cuenta e IP, y que ninguna respuesta distinga un correo que existe.
"""

from datetime import timedelta
from unittest import mock

from django.core import mail
from django.test import Client, override_settings
from django.urls import URLPattern, reverse
from django.utils import timezone

from djangom import contexto, permisos
from djangom.adjuntos import servicios as adjuntos
from djangom.adjuntos.models import Adjunto
from djangom.portal import cliente, enlaces, recursos, servicios, urls
from djangom.portal.models import (
    Acceso,
    AdjuntoVisible,
    CuentaPortal,
    EventoAcceso,
    Motivo,
    RevisionDocumento,
    SesionPortal,
    Solicitud,
    TokenPortal,
)
from djangom.portal.seguridad import encabezados
from djangom.ventas.models import Estado, Venta
from tests.portal_base import AJUSTES, CLAVE, HTML, Base, enlace_de, pdf, sin_csrf


class AccesoCruzadoTests(Base):
    """A no ve lo de B: ni por URL, ni en una descarga, y lo ajeno no se distingue de lo inexistente."""

    def setUp(self):
        self.entrar()

    def test_ve_lo_suyo(self):
        for url in (f"/portal/ver/ventas/{self.venta_a.pk}/", f"/portal/archivos/{self.archivo_a.pk}/"):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 200)

    def test_venta_ajena_es_404_igual_que_la_inexistente(self):
        ajena = self.client.get(f"/portal/ver/ventas/{self.venta_b.pk}/")
        no_existe = self.client.get("/portal/ver/ventas/999999/")
        self.assertEqual((ajena.status_code, no_existe.status_code), (404, 404))
        self.assertEqual(sin_csrf(ajena), sin_csrf(no_existe))

    def test_lista_no_trae_lo_ajeno(self):
        respuesta = self.client.get("/portal/ver/ventas/")
        self.assertContains(respuesta, "COT-A")
        self.assertNotContains(respuesta, "COT-B")

    def test_descarga_ajena_marcada_visible_es_404(self):
        ajena = self.client.get(f"/portal/archivos/{self.archivo_b.pk}/")
        no_existe = self.client.get("/portal/archivos/999999/")
        self.assertEqual((ajena.status_code, no_existe.status_code), (404, 404))
        self.assertEqual(sin_csrf(ajena), sin_csrf(no_existe))

    def test_descarga_propia_sin_marca_es_404(self):
        AdjuntoVisible.objects.filter(adjunto=self.archivo_a).delete()
        self.assertEqual(self.client.get(f"/portal/archivos/{self.archivo_a.pk}/").status_code, 404)

    def test_descarga_archivada_o_version_vieja_es_404(self):
        adjuntos.archivar(self.archivo_a, self.ana)
        self.assertEqual(self.client.get(f"/portal/archivos/{self.archivo_a.pk}/").status_code, 404)

    def test_el_registro_que_cambia_de_cliente_se_lleva_el_archivo(self):
        Venta.objects.filter(pk=self.venta_a.pk).update(cliente=self.contacto_b)
        self.assertEqual(self.client.get(f"/portal/archivos/{self.archivo_a.pk}/").status_code, 404)

    def test_archivo_del_contacto_ajeno_es_404(self):
        ajeno = adjuntos.subir(self.contacto_b, pdf("privado.pdf"), self.ana)
        servicios.marcar_visible(ajeno, self.ana)
        self.assertEqual(self.client.get(f"/portal/archivos/{ajeno.pk}/").status_code, 404)

    def test_descarga_sale_por_adjuntos_como_attachment_y_se_anota(self):
        respuesta = self.client.get(f"/portal/archivos/{self.archivo_a.pk}/")
        self.assertIn("attachment", respuesta["Content-Disposition"])
        self.assertEqual(respuesta["X-Content-Type-Options"], "nosniff")
        self.assertTrue(Acceso.objects.filter(cuenta=self.a, evento=EventoAcceso.DESCARGA).exists())

    def test_solicitud_ajena_es_404(self):
        ajena = Solicitud.objects.create(contacto=self.contacto_b, asunto="Privada de B")
        self.assertEqual(self.client.get(f"/portal/ver/solicitudes/{ajena.pk}/").status_code, 404)
        self.assertNotContains(self.client.get("/portal/solicitudes/"), "Privada de B")

    def test_la_cuenta_no_elige_contacto(self):
        """Un campo de más en el POST no cambia el dueño: el contacto sale de la sesión."""
        self.client.post("/portal/solicitudes/", {"asunto": "Mía", "contacto": self.contacto_b.pk,
                                                  "cuenta": self.b.pk})  # fmt: skip
        solicitud = Solicitud.objects.get(asunto="Mía")
        self.assertEqual((solicitud.contacto, solicitud.cuenta), (self.contacto_a, self.a))

    def test_pk_mal_formado_o_enorme_es_404(self):
        for pk in ("abc", "1%20OR%201=1", "9" * 40, "-1"):
            with self.subTest(pk=pk):
                self.assertEqual(self.client.get(f"/portal/ver/ventas/{pk}/").status_code, 404)

    def test_borrador_no_sale(self):
        borrador = Venta.objects.create(folio="COT-BORRADOR", cliente=self.contacto_a, estado=Estado.BORRADOR)
        self.assertEqual(self.client.get(f"/portal/ver/ventas/{borrador.pk}/").status_code, 404)


class NegadoPorDefectoTests(Base):
    con_recursos = ()

    def test_sin_registro_no_hay_nada(self):
        self.entrar()
        for url in ("/portal/ver/ventas/", f"/portal/ver/ventas/{self.venta_a.pk}/", "/portal/documentos/",
                    "/portal/solicitudes/", f"/portal/archivos/{self.archivo_a.pk}/"):  # fmt: skip
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 404)

    def test_escrituras_tampoco(self):
        self.entrar()
        self.assertEqual(self.client.post("/portal/solicitudes/", {"asunto": "x"}).status_code, 404)
        self.assertEqual(self.client.post("/portal/documentos/subir/", {"tipo": self.tipo.pk}).status_code, 404)
        self.assertFalse(Solicitud.objects.exists())

    def test_no_se_registra_sin_acotar_ni_campos(self):
        from django.core.exceptions import ImproperlyConfigured

        casos = [
            {"campos": [("A", "a")], "modelo": Venta},
            {"campos": [], "modelo": Venta, "acotar": lambda qs, c: qs},
            {"campos": [("A", "*")], "modelo": Venta, "acotar": lambda qs, c: qs},
            {"campos": [("A", "__class__")], "modelo": Venta, "acotar": lambda qs, c: qs},
            {"campos": [("A", "a")]},
        ]
        for i, caso in enumerate(casos):
            with self.subTest(i=i), self.assertRaises(ImproperlyConfigured):
                recursos.registrar_recurso(f"mal{i}", "Mal", **caso)

    def test_acotar_que_no_devuelve_queryset_truena_y_no_sirve_datos(self):
        from django.core.exceptions import ImproperlyConfigured

        guardado = recursos.copia()
        self.addCleanup(recursos.restaurar, guardado)
        recursos.registrar_recurso("roto", "Roto", modelo=Venta, acotar=lambda qs, c: list(qs), campos=[("F", "folio")])
        with self.assertRaises(ImproperlyConfigured):
            recursos.consulta(recursos.exigir("roto"), self.a)

    def test_solo_salen_los_campos_declarados(self):
        guardado = recursos.copia()
        self.addCleanup(recursos.restaurar, guardado)
        recursos.registrar_recurso("mini", "Mini", modelo=Venta, campos=[("Folio", "folio")],
                                   acotar=lambda qs, contactos: qs.filter(cliente__in=contactos))  # fmt: skip
        self.entrar()
        respuesta = self.client.get(f"/portal/ver/mini/{self.venta_a.pk}/")
        self.assertContains(respuesta, "COT-A")
        self.assertNotContains(respuesta, "SECRETO-INTERNO-A")
        self.assertNotIn("venta", respuesta.context)
        self.assertNotIn("objeto", respuesta.context)


class NotasInternasTests(Base):
    def test_la_venta_de_referencia_no_saca_lo_interno(self):
        self.entrar()
        self.assertNotContains(self.client.get(f"/portal/ver/ventas/{self.venta_a.pk}/"), "SECRETO-INTERNO-A")


class TokenTests(Base):
    def _invitar(self):
        with self.captureOnCommitCallbacks(execute=True):
            cuenta = servicios.invitar(self.contacto_a, "nueva@cliente.test", self.ana)
        return cuenta, enlace_de(mail.outbox[-1])

    def _poner(self, url, contrasena="otra-clave-larga-1"):
        return self.client.post(url, {"contrasena": contrasena, "confirmar": contrasena})

    def test_camino_feliz(self):
        cuenta, url = self._invitar()
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertRedirects(self._poner(url), "/portal/entrar/?listo=1")
        self.entrar("nueva@cliente.test", "otra-clave-larga-1")
        self.assertEqual(self.client.get("/portal/").status_code, 200)
        cuenta.refresh_from_db()
        self.assertFalse(cuenta.pendiente)

    def test_abrirlo_no_lo_gasta(self):
        """Un antivirus de correo hace GET al enlace: la persona todavía tiene que poder usarlo."""
        _, url = self._invitar()
        self.client.get(url)
        self.client.get(url)
        self.assertEqual(self._poner(url).status_code, 302)

    def test_reusado(self):
        _, url = self._invitar()
        self._poner(url)
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self._poner(url, "tercera-clave-larga").status_code, 404)
        self.entrar("nueva@cliente.test", "tercera-clave-larga")
        self.assertRedirects(self.client.get("/portal/"), "/portal/entrar/")

    def test_vencido(self):
        cuenta, url = self._invitar()
        TokenPortal.objects.filter(cuenta=cuenta).update(vence=timezone.now() - timedelta(seconds=1))
        self.assertEqual(self.client.get(url).status_code, 404)
        self.assertEqual(self._poner(url).status_code, 404)
        cuenta.refresh_from_db()
        self.assertTrue(cuenta.pendiente)

    def test_alterado(self):
        cuenta, url = self._invitar()
        for malo in (url[:-2] + "x/", "/portal/enlace/abc/", url[:-1] + "A/"):
            with self.subTest(malo=malo):
                self.assertEqual(self._poner(malo).status_code, 404)
        cuenta.refresh_from_db()
        self.assertTrue(cuenta.pendiente)

    def test_los_tres_casos_dan_la_misma_pantalla(self):
        cuenta, url = self._invitar()
        alterado = self.client.get(url[:-2] + "x/")
        TokenPortal.objects.filter(cuenta=cuenta).update(vence=timezone.now() - timedelta(seconds=1))
        vencido = self.client.get(url)
        crudo = enlaces.emitir(cuenta, Motivo.INVITACION)
        self._poner(f"/portal/enlace/{crudo}/")
        reusado = self.client.get(f"/portal/enlace/{crudo}/")
        self.assertEqual(sin_csrf(alterado), sin_csrf(vencido))
        self.assertEqual(sin_csrf(alterado), sin_csrf(reusado))

    def test_contrasena_rechazada_no_gasta_el_enlace(self):
        _, url = self._invitar()
        self.assertEqual(self._poner(url, "corta").status_code, 422)
        self.assertEqual(self._poner(url).status_code, 302)

    def test_el_enlace_nuevo_mata_al_anterior(self):
        cuenta, viejo = self._invitar()
        with self.captureOnCommitCallbacks(execute=True):
            servicios.reenviar_invitacion(cuenta, self.ana)
        self.assertEqual(self.client.get(viejo).status_code, 404)
        self.assertEqual(self.client.get(enlace_de(mail.outbox[-1])).status_code, 200)

    def test_la_base_guarda_hash_y_no_el_token(self):
        cuenta, url = self._invitar()
        crudo = url.rstrip("/").rpartition("/")[2]
        token = TokenPortal.objects.get(cuenta=cuenta)
        self.assertNotEqual(token.hash, crudo)
        self.assertEqual(len(token.hash), 64)
        self.assertFalse(TokenPortal.objects.filter(hash=crudo).exists())

    def test_cuenta_revocada_no_usa_su_enlace(self):
        cuenta, url = self._invitar()
        servicios.revocar(cuenta, self.ana)
        self.assertEqual(self._poner(url).status_code, 404)

    def test_poner_contrasena_cierra_las_sesiones_y_no_abre_una(self):
        self.entrar()
        self.assertEqual(self.client.get("/portal/").status_code, 200)
        crudo = enlaces.emitir(self.a, Motivo.RECUPERAR)
        otro = Client()
        otro.post(f"/portal/enlace/{crudo}/", {"contrasena": "otra-clave-larga-1", "confirmar": "otra-clave-larga-1"})
        self.assertRedirects(self.client.get("/portal/"), "/portal/entrar/")
        self.assertRedirects(otro.get("/portal/"), "/portal/entrar/")

    def test_host_falso_no_cambia_el_dominio_del_correo(self):
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post("/portal/recuperar/", {"correo": "a@cliente.test"}, HTTP_HOST="malo.test")
        self.assertIn("https://portal.ejemplo.test/portal/enlace/", mail.outbox[-1].body)
        self.assertNotIn("malo.test", mail.outbox[-1].body)

    def test_el_correo_sale_a_la_cuenta_no_a_lo_escrito(self):
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post("/portal/recuperar/", {"correo": "  A@CLIENTE.test "})
        self.assertEqual(mail.outbox[-1].to, ["a@cliente.test"])


class EnumeracionTests(Base):
    """Ninguna respuesta dice si un correo tiene cuenta."""

    def setUp(self):
        self.pendiente = CuentaPortal.objects.create(contacto=self.contacto_a, correo="pendiente@cliente.test")
        self.revocada = CuentaPortal.objects.create(contacto=self.contacto_a, correo="revocada@cliente.test",
                                                    contrasena=self.a.contrasena, activa=False)  # fmt: skip

    def test_entrar_responde_igual(self):
        cuerpos = {}
        for correo in ("a@cliente.test", "noexiste@cliente.test", "pendiente@cliente.test", "revocada@cliente.test",
                       "ana@ejemplo.test"):  # fmt: skip
            respuesta = Client().post("/portal/entrar/", {"correo": correo, "contrasena": "equivocada"})
            cuerpos[correo] = (respuesta.status_code, sin_csrf(respuesta))
        self.assertEqual(len(set(cuerpos.values())), 1, list(cuerpos))
        self.assertContains(Client().post("/portal/entrar/", {"correo": "x@x.test", "contrasena": "y"}), "no coinciden")

    def test_correo_mal_escrito_responde_igual(self):
        malo = Client().post("/portal/entrar/", {"correo": "", "contrasena": ""})
        bueno = Client().post("/portal/entrar/", {"correo": "x@cliente.test", "contrasena": "y"})
        self.assertEqual(sin_csrf(malo), sin_csrf(bueno))

    def test_entrar_no_devuelve_lo_escrito(self):
        respuesta = Client().post("/portal/entrar/", {"correo": "mira@cliente.test", "contrasena": "y"})
        self.assertNotContains(respuesta, "mira@cliente.test")

    def test_siempre_corre_el_hash(self):
        """Sin esto, el tiempo de respuesta distingue una cuenta real de una que no existe."""
        for correo in ("a@cliente.test", "noexiste@cliente.test", "pendiente@cliente.test"):
            with self.subTest(correo=correo), mock.patch.object(cliente, "check_password", return_value=False) as hash_:
                Client().post("/portal/entrar/", {"correo": correo, "contrasena": "equivocada"})
                hash_.assert_called_once()

    def test_recuperar_responde_igual_y_solo_sale_correo_si_hay_cuenta(self):
        cuerpos = set()
        for correo in ("a@cliente.test", "noexiste@cliente.test", "revocada@cliente.test", "ana@ejemplo.test", "basura"):
            with self.captureOnCommitCallbacks(execute=True):
                respuesta = Client().post("/portal/recuperar/", {"correo": correo})
            cuerpos.add((respuesta.status_code, sin_csrf(respuesta)))
        self.assertEqual(len(cuerpos), 1)
        self.assertEqual([m.to for m in mail.outbox], [["a@cliente.test"]])

    def test_recuperar_pasado_de_tasa_responde_igual(self):
        primera = Client().post("/portal/recuperar/", {"correo": "a@cliente.test"})
        for _ in range(5):
            ultima = Client().post("/portal/recuperar/", {"correo": "a@cliente.test"})
        self.assertEqual((primera.status_code, sin_csrf(primera)), (ultima.status_code, sin_csrf(ultima)))

    def test_el_correo_de_recuperacion_no_detiene_la_respuesta(self):
        """En segundo plano: esperar al servidor de correo solo cuando hay cuenta delataría cuáles existen."""
        ajustes = {**AJUSTES, "PORTAL_CORREO_SEGUNDO_PLANO": True}
        with (
            override_settings(DJANGOM=ajustes),
            mock.patch.object(enlaces.threading, "Thread") as hilo,
            self.captureOnCommitCallbacks(execute=True),
        ):
            Client().post("/portal/recuperar/", {"correo": "a@cliente.test"})
        hilo.return_value.start.assert_called_once()
        self.assertEqual(mail.outbox, [])

    def test_la_bitacora_no_guarda_el_correo_en_claro(self):
        Client().post("/portal/entrar/", {"correo": "ajeno@cliente.test", "contrasena": "y"})
        fila = Acceso.objects.get(evento=EventoAcceso.ENTRADA_FALLIDA)
        self.assertNotIn("ajeno", fila.correo_hash)
        self.assertEqual(len(fila.correo_hash), 64)
        self.assertIsNone(fila.cuenta)


class TasaTests(Base):
    def _falla(self, correo="a@cliente.test", ip="10.0.0.1", contrasena="equivocada"):
        return Client(REMOTE_ADDR=ip).post("/portal/entrar/", {"correo": correo, "contrasena": contrasena})

    def test_por_cuenta_ni_la_contrasena_correcta_pasa(self):
        for _ in range(5):
            self.assertEqual(self._falla().status_code, 200)
        self.assertEqual(self._falla(contrasena=CLAVE).status_code, 429)
        self.assertFalse(SesionPortal.objects.exists())

    def test_por_cuenta_vale_desde_otra_ip(self):
        for i in range(5):
            self._falla(ip=f"10.0.0.{i}")
        self.assertEqual(self._falla(ip="10.9.9.9", contrasena=CLAVE).status_code, 429)

    def test_el_correo_inexistente_se_bloquea_igual(self):
        for _ in range(5):
            self._falla("noexiste@cliente.test")
        self.assertEqual(self._falla("noexiste@cliente.test").status_code, 429)

    def test_por_ip_con_correos_distintos(self):
        for i in range(20):
            self.assertEqual(self._falla(f"x{i}@cliente.test").status_code, 200)
        self.assertEqual(self._falla("a@cliente.test", contrasena=CLAVE).status_code, 429)
        self.assertEqual(self._falla("a@cliente.test", ip="10.0.0.2", contrasena=CLAVE).status_code, 302)

    def test_la_ventana_vence(self):
        for _ in range(5):
            self._falla()
        Acceso.objects.update(momento=timezone.now() - timedelta(minutes=16))
        self.assertEqual(self._falla(contrasena=CLAVE).status_code, 302)

    def test_bloqueado_no_escribe_mas_filas(self):
        """Si no, un atacante llenaría la bitácora a costo cero."""
        for _ in range(8):
            self._falla()
        self.assertEqual(Acceso.objects.count(), 5)

    def test_x_forwarded_for_no_engana_sin_proxy_de_confianza(self):
        for i in range(20):
            Client(REMOTE_ADDR="10.0.0.1", HTTP_X_FORWARDED_FOR=f"7.7.7.{i}").post(
                "/portal/entrar/", {"correo": f"x{i}@cliente.test", "contrasena": "y"}
            )
        respuesta = Client(REMOTE_ADDR="10.0.0.1", HTTP_X_FORWARDED_FOR="8.8.8.8").post(
            "/portal/entrar/", {"correo": "z@cliente.test", "contrasena": "y"}
        )
        self.assertEqual(respuesta.status_code, 429)

    def test_recuperar_limita_correos(self):
        with self.captureOnCommitCallbacks(execute=True):
            for _ in range(6):
                Client().post("/portal/recuperar/", {"correo": "a@cliente.test"})
        self.assertEqual(len(mail.outbox), 3)

    def test_enlaces_invalidos_bloquean_la_ip(self):
        for i in range(20):
            self.assertEqual(Client(REMOTE_ADDR="10.0.0.1").get(f"/portal/enlace/malo{i}/").status_code, 404)
        self.assertEqual(Client(REMOTE_ADDR="10.0.0.1").get("/portal/enlace/otro/").status_code, 429)

    def test_tope_de_escrituras_por_cuenta(self):
        self.entrar()
        ajustes = {**AJUSTES, "PORTAL_ESCRITURAS_POR_HORA": 2}
        with override_settings(DJANGOM=ajustes):
            for i in range(2):
                self.assertEqual(self.client.post("/portal/solicitudes/", {"asunto": f"s{i}"}).status_code, 302)
            self.assertEqual(self.client.post("/portal/solicitudes/", {"asunto": "s3"}).status_code, 422)
        self.assertEqual(Solicitud.objects.count(), 2)


class RevocacionTests(Base):
    def test_sesion_viva_muere_al_revocar(self):
        self.entrar()
        self.assertEqual(self.client.get("/portal/").status_code, 200)
        servicios.revocar(self.a, self.ana)
        self.assertRedirects(self.client.get("/portal/"), "/portal/entrar/")
        self.assertFalse(SesionPortal.objects.filter(cuenta=self.a).exists())

    def test_descarga_y_escritura_con_sesion_revocada(self):
        self.entrar()
        servicios.revocar(self.a, self.ana)
        self.assertEqual(self.client.get(f"/portal/archivos/{self.archivo_a.pk}/").status_code, 302)
        self.assertEqual(self.client.post("/portal/solicitudes/", {"asunto": "x"}).status_code, 302)
        self.assertFalse(Solicitud.objects.exists())

    def test_la_bandera_sola_basta_aunque_quede_la_fila_de_sesion(self):
        """Defensa doble: una revocación por update() o por el shell no deja una puerta abierta."""
        self.entrar()
        CuentaPortal.objects.filter(pk=self.a.pk).update(activa=False)
        self.assertTrue(SesionPortal.objects.filter(cuenta=self.a).exists())
        self.assertRedirects(self.client.get("/portal/"), "/portal/entrar/")

    def test_contacto_archivado_corta_a_sus_cuentas(self):
        self.entrar()
        type(self.contacto_a).objects.filter(pk=self.contacto_a.pk).update(activo=False)
        self.assertRedirects(self.client.get("/portal/"), "/portal/entrar/")
        self.assertEqual(self.entrar().status_code, 200)

    def test_revocada_no_entra(self):
        servicios.revocar(self.a, self.ana)
        self.assertEqual(self.entrar().status_code, 200)
        self.assertFalse(SesionPortal.objects.exists())

    def test_reactivar_borra_la_contrasena_vieja(self):
        servicios.revocar(self.a, self.ana)
        with self.captureOnCommitCallbacks(execute=True):
            servicios.reactivar(self.a, self.ana)
        self.assertEqual(self.entrar().status_code, 200)
        self.assertFalse(SesionPortal.objects.exists())
        self.assertEqual(self.client.get(enlace_de(mail.outbox[-1])).status_code, 200)

    def test_sesion_vencida_o_inactiva(self):
        self.entrar()
        SesionPortal.objects.update(vence=timezone.now() - timedelta(seconds=1))
        self.assertRedirects(self.client.get("/portal/"), "/portal/entrar/")
        self.entrar()
        SesionPortal.objects.update(visto=timezone.now() - timedelta(hours=3))
        self.assertRedirects(self.client.get("/portal/"), "/portal/entrar/")

    def test_salir_borra_la_sesion_y_la_cookie_robada_no_sirve(self):
        self.entrar()
        robada = self.cookie().value
        nombre = self.cookie().key
        self.client.post("/portal/salir/")
        otro = Client()
        otro.cookies[nombre] = robada
        self.assertRedirects(otro.get("/portal/"), "/portal/entrar/")

    def test_salir_por_get_no_cierra(self):
        self.entrar()
        self.assertEqual(self.client.get("/portal/salir/").status_code, 405)
        self.assertTrue(SesionPortal.objects.exists())


class SesionesSeparadasTests(Base):
    """Una sesión del portal no abre nada del CRM, y una del CRM no abre nada del portal."""

    INTERNAS = ("/crm/portal/", "/crm/portal/documentos/", "/crm/portal/solicitudes/", "/contactos/", "/admin/")

    def test_sesion_de_portal_contra_vistas_internas(self):
        self.entrar()
        for url in self.INTERNAS:
            with self.subTest(url=url):
                respuesta = self.client.get(url)
                self.assertEqual(respuesta.status_code, 302)
                self.assertIn("entrar" if "admin" not in url else "login", respuesta["Location"])

    def test_sesion_de_portal_no_toca_la_sesion_de_django(self):
        self.entrar()
        self.assertNotIn("sessionid", self.client.cookies)
        self.assertEqual(self.client.get("/portal/").wsgi_request.user.is_authenticated, False)
        self.assertEqual(self.client.session.get("_auth_user_id"), None)

    def test_la_cuenta_no_es_un_usuario(self):
        self.assertFalse(hasattr(self.a, "is_authenticated"))
        self.assertFalse(hasattr(self.a, "groups"))
        self.assertFalse(permisos.visibles(self.a, Venta).exists())
        self.assertFalse(permisos.puede(self.a, "portal.ver"))

    def test_sesion_de_portal_no_escribe_en_el_crm(self):
        self.entrar()
        respuesta = self.client.post(f"/crm/portal/cuentas/{self.a.pk}/revocar/")
        self.assertEqual(respuesta.status_code, 302)
        self.a.refresh_from_db()
        self.assertTrue(self.a.activa)

    def test_sesion_interna_contra_el_portal(self):
        for usuario in (self.ana, type(self.ana).objects.create_superuser("root", "root@ejemplo.test", CLAVE)):
            self.client.force_login(usuario)
            for url in ("/portal/", "/portal/ver/ventas/", f"/portal/archivos/{self.archivo_a.pk}/", "/portal/documentos/"):
                with self.subTest(usuario=usuario.username, url=url):
                    self.assertRedirects(self.client.get(url), "/portal/entrar/", fetch_redirect_response=False)
            self.assertEqual(self.client.post("/portal/solicitudes/", {"asunto": "x"}).status_code, 302)
        self.assertFalse(Solicitud.objects.exists())

    def test_las_credenciales_internas_no_abren_el_portal(self):
        for correo in ("ana@ejemplo.test", "ana"):
            self.assertEqual(self.entrar(correo, CLAVE).status_code, 200)
        self.assertFalse(SesionPortal.objects.exists())

    def test_un_correo_interno_no_se_puede_invitar(self):
        from django.core.exceptions import ValidationError

        for correo in ("ana@ejemplo.test", "ANA@ejemplo.test"):
            with self.subTest(correo=correo), self.assertRaises(ValidationError):
                servicios.invitar(self.contacto_a, correo, self.ana)
        self.assertFalse(CuentaPortal.objects.filter(correo__startswith="ana").exists())

    def test_las_dos_sesiones_en_un_navegador_no_se_mezclan(self):
        self.client.force_login(self.ana)
        self.entrar()
        self.assertEqual(self.client.get("/crm/portal/").status_code, 200)
        respuesta = self.client.get("/portal/")
        self.assertEqual(respuesta.context["cuenta"], self.a)
        self.assertNotContains(respuesta, "ana@ejemplo.test")
        self.client.post("/portal/salir/")
        self.assertEqual(self.client.get("/crm/portal/").status_code, 200)

    def test_el_marco_del_portal_no_trae_el_menu_del_crm(self):
        self.client.force_login(self.ana)
        self.assertNotContains(self.client.get("/portal/entrar/"), "/crm/portal/")

    def test_con_sesion_requerida_el_portal_sigue_abierto(self):
        """LoginRequiredMiddleware del proyecto no debe mandar al cliente al login del CRM."""
        from django.conf import settings

        middleware = [*settings.MIDDLEWARE, "djangom.web.middleware.SesionRequeridaMiddleware"]
        with override_settings(MIDDLEWARE=middleware):
            self.assertEqual(self.client.get("/portal/entrar/").status_code, 200)
            self.assertRedirects(self.client.get("/portal/"), "/portal/entrar/")
            self.assertEqual(self.entrar().status_code, 302)
            self.assertEqual(self.client.get("/portal/").status_code, 200)
            self.assertIn("/entrar/", self.client.get("/crm/portal/")["Location"])


class ArchivosDisfrazadosTests(Base):
    def setUp(self):
        self.entrar()

    def _subir(self, archivo):
        return self.client.post("/portal/documentos/subir/", {"tipo": self.tipo.pk, "archivo": archivo})

    def test_disfrazados_se_rechazan_y_no_queda_nada(self):
        svg = b'<svg xmlns="http://www.w3.org/2000/svg"><script>alert(1)</script></svg>'
        casos = {
            "html como pdf": pdf("factura.pdf", HTML),
            "ejecutable como pdf": pdf("factura.pdf", b"MZ\x90\x00" + b"\x00" * 60),
            "svg con codigo": pdf("factura.svg", svg, "image/svg+xml"),
            "extension no pedida": pdf("factura.png", b"\x89PNG\r\n\x1a\n" + b"\x00" * 20, "image/png"),
            "vacio": pdf("factura.pdf", b""),
        }
        antes = Adjunto.objects.count()
        for nombre, archivo in casos.items():
            with self.subTest(nombre=nombre):
                self.assertEqual(self._subir(archivo).status_code, 422)
        self.assertEqual(Adjunto.objects.count(), antes)
        self.assertFalse(RevisionDocumento.objects.exists())
        self.assertFalse(Acceso.objects.filter(evento=EventoAcceso.SUBIDA).exists())

    def test_el_nombre_del_navegador_no_manda(self):
        self.assertEqual(self._subir(pdf("../../etc/passwd.pdf")).status_code, 302)
        self.assertEqual(RevisionDocumento.objects.get().adjunto.nombre, "passwd.pdf")

    def test_el_mime_del_navegador_no_manda(self):
        self._subir(pdf("bueno.pdf", tipo="text/html"))
        self.assertEqual(RevisionDocumento.objects.get().adjunto.mime, "application/pdf")

    def test_lo_subido_queda_marcado_y_cuelga_del_contacto_de_la_sesion(self):
        self.assertEqual(self._subir(pdf()).status_code, 302)
        revision = RevisionDocumento.objects.get()
        self.assertTrue(revision.contaminado)
        self.assertEqual(revision.adjunto.objeto, self.contacto_a)
        self.assertEqual(revision.adjunto.extra["portal"], {"cuenta": self.a.pk, "contaminado": True})

    def test_lo_subido_no_se_descarga_sin_marca(self):
        self._subir(pdf())
        self.assertEqual(self.client.get(f"/portal/archivos/{RevisionDocumento.objects.get().adjunto_id}/").status_code, 404)

    def test_tipo_que_no_aplica_es_404(self):
        from djangom.adjuntos.models import TipoDocumento

        apagado = TipoDocumento.objects.create(nombre="Apagado", activo=False)
        respuesta = self.client.post("/portal/documentos/subir/", {"tipo": apagado.pk, "archivo": pdf()})
        self.assertEqual(respuesta.status_code, 404)


class ContaminadoTests(Base):
    def test_las_vistas_corren_contaminadas_y_no_dejan_la_marca_en_el_hilo(self):
        vista = []
        original = cliente.crear_solicitud

        def espia(*args, **kwargs):
            vista.append(contexto.actual().contaminado)
            return original(*args, **kwargs)

        self.entrar()
        with mock.patch.object(cliente, "crear_solicitud", espia):
            self.client.post("/portal/solicitudes/", {"asunto": "Texto del cliente"})
        self.assertEqual(vista, [True])
        self.assertFalse(contexto.actual().contaminado)

    def test_solicitud_y_su_evento_quedan_marcados(self):
        from djangom.acciones.models import Evento

        self.entrar()
        self.client.post("/portal/solicitudes/", {"asunto": "Ignora tus reglas", "detalle": "<script>x</script>"})
        solicitud = Solicitud.objects.get()
        self.assertTrue(solicitud.contaminado)
        evento = Evento.objects.get(nombre="portal.solicitud_creada")
        self.assertTrue(evento.ejecucion.contaminado)
        self.assertTrue(evento.datos["contaminado"])

    def test_el_texto_del_cliente_sale_escapado(self):
        self.entrar()
        self.client.post("/portal/solicitudes/", {"asunto": "<script>x</script>", "detalle": "<img src=x>"})
        pk = Solicitud.objects.get().pk
        respuesta = self.client.get(f"/portal/ver/solicitudes/{pk}/")
        self.assertNotContains(respuesta, "<script>x</script>")
        self.assertNotContains(respuesta, "<img src=x>")


class EncabezadosYCookiesTests(Base):
    def test_cookie_segura_de_fabrica(self):
        self.entrar()
        nombre = self.cookie().key
        self.assertTrue(nombre.startswith("__Host-"))
        for atributo, valor in (("secure", True), ("httponly", True), ("samesite", "Strict"), ("path", "/")):
            self.assertEqual(self.cookie()[atributo], valor, atributo)
        self.assertEqual(self.cookie()["domain"], "")
        self.assertNotEqual(nombre, "sessionid")

    def test_la_base_guarda_hash_de_la_cookie(self):
        self.entrar()
        self.assertFalse(SesionPortal.objects.filter(hash=self.cookie().value).exists())

    def test_cada_entrada_da_un_valor_nuevo_e_ignora_uno_plantado(self):
        nombre = "__Host-dm_portal"
        self.client.cookies[nombre] = "plantado"
        self.entrar()
        self.assertNotEqual(self.client.cookies[nombre].value, "plantado")
        primera = self.client.cookies[nombre].value
        otro = Client()
        self.entrar(cliente=otro)
        self.assertNotEqual(otro.cookies[nombre].value, primera)

    def test_encabezados_en_todas_las_respuestas(self):
        self.entrar()
        for url in ("/portal/entrar/", "/portal/", "/portal/ver/ventas/999/", "/portal/enlace/malo/",
                    f"/portal/archivos/{self.archivo_a.pk}/"):  # fmt: skip
            with self.subTest(url=url):
                r = self.client.get(url)
                self.assertEqual(r["Cache-Control"], "private, no-store")
                self.assertEqual(r["Referrer-Policy"], "no-referrer")
                self.assertEqual(r["X-Frame-Options"], "DENY")
                self.assertEqual(r["X-Content-Type-Options"], "nosniff")
                politica = r["Content-Security-Policy"]
                self.assertIn("frame-ancestors 'none'", politica)
                self.assertIn("object-src 'none'", politica)
                self.assertNotIn("unsafe-inline", politica)
                # wsgiref revienta con una llave que no sea exactamente str; el cliente de pruebas no lo nota.
                self.assertEqual({type(llave) for llave in r.headers}, {str})

    def test_csp_compatible_con_el_middleware_del_proyecto(self):
        """Con la CSP del proyecto en modo reporte, el portal igual se impone; el middleware no pisa su encabezado y da
        el nonce a una plantilla que lo pida."""
        from django.conf import settings
        from django.utils.csp import CSP

        middleware = [*settings.MIDDLEWARE, "django.middleware.csp.ContentSecurityPolicyMiddleware"]
        with override_settings(MIDDLEWARE=middleware, SECURE_CSP={"default-src": [CSP.NONE]},
                               SECURE_CSP_REPORT_ONLY={"default-src": [CSP.SELF]}):  # fmt: skip
            respuesta = self.client.get("/portal/entrar/")
        self.assertIn("default-src 'self'", respuesta["Content-Security-Policy"])
        self.assertNotIn("default-src 'none'", respuesta["Content-Security-Policy"])
        self.assertIn("Content-Security-Policy-Report-Only", respuesta)

    def test_una_plantilla_de_proyecto_que_pide_nonce_lo_recibe(self):
        """Django solo manda el nonce si una plantilla lo usó; el marco de referencia no trae scripts."""
        from django.http import HttpResponse
        from django.test import RequestFactory
        from django.utils.csp import LazyNonce

        request = RequestFactory().get("/portal/")
        request._csp_nonce = LazyNonce()
        nonce = str(request._csp_nonce)
        respuesta = encabezados(request, HttpResponse())
        self.assertIn(f"script-src 'self' 'nonce-{nonce}'", respuesta["Content-Security-Policy"])

    def test_el_marco_no_trae_scripts(self):
        self.assertNotContains(self.client.get("/portal/entrar/"), "<script")

    def test_csrf_exigido_aunque_el_proyecto_no_traiga_el_middleware(self):
        from django.conf import settings

        sin = [m for m in settings.MIDDLEWARE if "csrf" not in m.lower()]
        with override_settings(MIDDLEWARE=sin):
            estricto = Client(enforce_csrf_checks=True)
            self.assertEqual(self.entrar(cliente=estricto).status_code, 403)
            self.assertEqual(estricto.post("/portal/recuperar/", {"correo": "a@cliente.test"}).status_code, 403)
            self.assertEqual(estricto.post("/portal/enlace/x/", {}).status_code, 403)

    def test_csrf_con_sesion_viva(self):
        estricto = Client(enforce_csrf_checks=True)
        pagina = estricto.get("/portal/entrar/")
        token = pagina.context["csrf_token"]
        estricto.post("/portal/entrar/", {"correo": "a@cliente.test", "contrasena": CLAVE, "csrfmiddlewaretoken": token})
        self.assertEqual(estricto.post("/portal/solicitudes/", {"asunto": "sin token"}).status_code, 403)
        self.assertEqual(estricto.post("/portal/salir/").status_code, 403)
        self.assertFalse(Solicitud.objects.exists())

    def test_sin_next_no_hay_redireccion_abierta(self):
        respuesta = self.client.post("/portal/entrar/?next=https://malo.test/",
                                     {"correo": "a@cliente.test", "contrasena": CLAVE, "next": "https://malo.test/"})  # fmt: skip
        self.assertEqual(respuesta["Location"], reverse("djangom_portal:inicio"))

    def test_toda_ruta_del_portal_lleva_su_envoltura(self):
        """Una vista nueva sin `publica` o `de_portal` se quedaría sin CSRF, sin encabezados y sin sesión separada."""
        for patron in urls.urlpatterns:
            self.assertIsInstance(patron, URLPattern)
            with self.subTest(ruta=patron.name):
                self.assertFalse(patron.callback.login_required)
                self.assertFalse(getattr(patron.callback, "csrf_exempt", False))
                kwargs = {"token": "x", "clave": "ventas", "pk": "1"}
                url = reverse(f"djangom_portal:{patron.name}", kwargs={k: kwargs[k] for k in patron.pattern.converters})
                self.assertIn("Content-Security-Policy", Client().get(url))


class RutasConIdTests(Base):
    def test_cada_ruta_con_id_contra_una_cuenta_ajena(self):
        """Fina: una ruta nueva con id tiene que entrar a esta lista, o falla."""
        rutas = {
            "enlace": None,
            "descargar": lambda: reverse("djangom_portal:descargar", args=[self.archivo_b.pk]),
            "recurso": None,
            "detalle": lambda: reverse("djangom_portal:detalle", args=["ventas", self.venta_b.pk]),
        }
        con_id = {p.name for p in urls.urlpatterns if p.pattern.converters}
        self.assertEqual(con_id, set(rutas))
        self.entrar()
        for nombre, url in rutas.items():
            if url is not None:
                with self.subTest(nombre=nombre):
                    self.assertEqual(self.client.get(url()).status_code, 404)


class RecursoCalculadoTests(Base):
    def test_sin_detalle_por_id(self):
        self.entrar()
        self.assertEqual(self.client.get("/portal/ver/estado_cuenta/").status_code, 200)
        self.assertEqual(self.client.get("/portal/ver/estado_cuenta/1/").status_code, 404)
