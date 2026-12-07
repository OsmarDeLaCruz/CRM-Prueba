"""djangom.bandeja: pantallas de referencia, SSE con su reserva de sondeo y Web Push con un emisor doble. Web Push real
(un navegador suscrito, FCM, APNs) no se prueba aquí."""

import json
from unittest import mock

from asgiref.sync import async_to_sync
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from django.urls import reverse

from djangom.bandeja import push, tiempo_real
from djangom.bandeja.models import AdjuntoDeMensaje, Bandeja, Cambio, Direccion, EstadoEntrega, Mensaje, SuscripcionPush
from tests.bandeja_base import AJUSTES, Base, CanalDoble, entrante
from tests.test_bandeja import PNG


def url(nombre, *args):
    return reverse(f"djangom_bandeja:{nombre}", args=args)


class PantallasTests(Base):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.ana)

    def test_lista_y_filtros(self):
        self.postear(entrante("m1", "p1", nombre="Juana", cuerpo="Hola"), id_evento="e1")
        self.postear(entrante("m2", "p2", nombre="Pedro", cuerpo="Adiós"), id_evento="e2")
        r = self.client.get(url("lista"))
        self.assertContains(r, "Juana")
        self.assertContains(r, "Pedro")
        self.assertContains(r, "1 sin leer")
        r = self.client.get(url("lista"), {"q": "adios"})
        self.assertNotContains(r, "Juana")
        self.assertContains(r, "Pedro")
        self.assertNotContains(self.client.get(url("lista"), {"estado": "resuelta"}), "Pedro")
        self.assertNotContains(self.client.get(url("lista"), {"asignado": "yo"}), "Pedro")
        self.assertNotContains(self.client.get(url("lista"), {"periodo": "mes", "mes": "1", "anio": "2020"}), "Pedro")
        self.assertContains(self.client.get(url("lista"), {"periodo": "este_mes"}), "Pedro")

    def test_lista_no_ensena_lo_ajeno(self):
        self.postear(entrante(nombre="Ajena"), id_evento="e1", bandeja=self.otra)
        self.assertNotContains(self.client.get(url("lista")), "Ajena")

    def test_sin_permiso_403(self):
        self.client.force_login(self.sin_rol)
        self.assertEqual(self.client.get(url("lista")).status_code, 403)

    def test_conversacion_y_responder(self):
        self.postear(entrante(nombre="Juana", cuerpo="<b>Hola</b>"), id_evento="e1")
        pk = Mensaje.objects.get().conversacion_id
        r = self.client.get(url("conversacion", pk))
        self.assertContains(r, "&lt;b&gt;Hola&lt;/b&gt;")
        self.assertContains(r, 'name="archivos"')
        with self.captureOnCommitCallbacks(execute=True):
            r = self.client.post(url("operar", pk, "responder"), {"texto": "Buenas"})
        self.assertRedirects(r, url("conversacion", pk))
        self.assertEqual(CanalDoble.enviados[0].cuerpo, "Buenas")
        self.assertContains(self.client.get(url("conversacion", pk)), "Enviado")

    def test_responder_con_archivo_de_la_pantalla(self):
        c = self.conversacion()
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(url("operar", c.pk, "responder"), {"archivos": SimpleUploadedFile("a.png", PNG)})
        self.assertEqual(CanalDoble.enviados[0].tipo, "imagen")

    def test_el_formulario_se_adapta_a_las_capacidades(self):
        corto = Bandeja.objects.create(nombre="Corto", canal="corto")
        corto.agentes.add(self.ana)
        c = self.conversacion(bandeja=corto)
        r = self.client.get(url("conversacion", c.pk))
        self.assertNotContains(r, 'name="archivos"')
        self.assertNotContains(r, 'name="texto" rows="3"')
        self.assertContains(r, "no se le puede escribir")

    def test_un_canal_desinstalado_se_lee_pero_no_se_contesta(self):
        vieja = Bandeja.objects.create(nombre="Vieja", canal="ya_no_existe")
        vieja.agentes.add(self.ana)
        c = self.conversacion(bandeja=vieja)
        Mensaje.objects.create(bandeja=vieja, conversacion=c, direccion="entrante", cuerpo="Se lee")
        self.assertContains(self.client.get(url("conversacion", c.pk)), "Se lee")

    def test_error_de_negocio_se_muestra(self):
        c = self.conversacion()
        r = self.client.post(url("operar", c.pk, "responder"), {"texto": "x" * 200}, follow=True)
        self.assertContains(r, "100 caracteres")
        self.assertFalse(Mensaje.objects.exists())

    def test_operaciones(self):
        c = self.conversacion(sin_leer=2)
        self.client.post(url("operar", c.pk, "anotar"), {"texto": "Ojo"})
        self.assertEqual(Mensaje.objects.get().direccion, Direccion.NOTA)
        self.client.post(url("operar", c.pk, "estado"), {"estado": "pendiente"})
        self.client.post(url("operar", c.pk, "leida"))
        c.refresh_from_db()
        self.assertEqual((c.estado, c.sin_leer), ("pendiente", 0))
        self.client.post(url("operar", c.pk, "tomar"))
        c.refresh_from_db()
        self.assertEqual(c.asignado_a, self.ana)
        self.client.post(url("operar", c.pk, "asignar"), {"usuario_id": ""})
        c.refresh_from_db()
        self.assertIsNone(c.asignado_a)
        self.assertEqual(self.client.post(url("operar", c.pk, "inventada")).status_code, 404)
        self.assertEqual(self.client.get(url("operar", c.pk, "tomar")).status_code, 405)

    def test_lo_ajeno_404(self):
        c = self.conversacion(bandeja=self.otra)
        m = Mensaje.objects.create(bandeja=self.otra, conversacion=c, direccion="saliente", estado="fallido")
        CanalDoble.archivos = {"x": PNG}
        self.postear(entrante(adjuntos=[{"id_externo": "x", "mime": "image/png"}]), id_evento="e1", bandeja=self.otra)
        fila = AdjuntoDeMensaje.objects.get()
        for r in (
            self.client.get(url("conversacion", c.pk)), self.client.post(url("operar", c.pk, "tomar")),
            self.client.post(url("reintentar", m.pk)), self.client.get(url("adjunto", fila.pk)),
        ):  # fmt: skip
            self.assertEqual(r.status_code, 404)

    def test_lector_no_ve_el_formulario_ni_puede_postear(self):
        c = self.conversacion()
        self.client.force_login(self.lector)
        self.assertNotContains(self.client.get(url("conversacion", c.pk)), "Nota interna")
        self.assertEqual(self.client.post(url("operar", c.pk, "tomar")).status_code, 403)

    def test_reintentar_de_la_pantalla(self):
        c = self.conversacion()
        m = Mensaje.objects.create(bandeja=self.bandeja, conversacion=c, direccion="saliente", estado=EstadoEntrega.FALLIDO)
        self.assertContains(self.client.get(url("conversacion", c.pk)), "Reintentar")
        with self.captureOnCommitCallbacks(execute=True):
            self.client.post(url("reintentar", m.pk))
        m.refresh_from_db()
        self.assertEqual(m.estado, EstadoEntrega.ENVIADO)

    def test_descarga_del_adjunto(self):
        CanalDoble.archivos = {"x": PNG}
        self.postear(entrante(adjuntos=[{"id_externo": "x", "mime": "image/png"}]), id_evento="e1")
        fila = AdjuntoDeMensaje.objects.get()
        r = self.client.get(url("adjunto", fila.pk))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(b"".join(r.streaming_content), PNG)

    def test_region_parcial_para_repintar(self):
        c = self.conversacion()
        r = self.client.get(url("conversacion", c.pk), headers={"HX-Request": "true"})
        self.assertNotContains(r, "<html")
        self.assertNotContains(self.client.get(url("lista"), headers={"HX-Request": "true"}), "<html")


class TiempoRealTests(Base):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.ana)

    def test_sondeo(self):
        cursor = self.client.get(url("cambios")).json()["cursor"]
        self.postear(entrante(), id_evento="e1")
        self.postear(entrante(), id_evento="e2", bandeja=self.otra)
        datos = self.client.get(url("cambios"), {"desde": cursor}).json()
        self.assertEqual({c["bandeja"] for c in datos["cambios"]}, {self.bandeja.pk})
        self.assertEqual(datos["cursor"], datos["cambios"][-1]["id"])
        self.assertEqual(self.client.get(url("cambios"), {"desde": datos["cursor"]}).json()["cambios"], [])

    def test_sse_manda_lo_nuevo_sin_contenido_y_solo_lo_propio(self):
        self.postear(entrante(cuerpo="texto secreto"), id_evento="e1")
        self.postear(entrante(), id_evento="e2", bandeja=self.otra)
        with override_settings(DJANGOM={**AJUSTES, "BANDEJA_SSE_MAX_SEGUNDOS": 0}):
            r = self.client.get(url("eventos"), {"desde": 0})
            cuerpo = b"".join(r.streaming_content).decode()
        self.assertEqual(r["Content-Type"], "text/event-stream")
        self.assertEqual(r["Cache-Control"], "no-cache, no-store")
        self.assertIn("event: cambio", cuerpo)
        self.assertNotIn("secreto", cuerpo)
        self.assertEqual(cuerpo.count("event: cambio"), Cambio.objects.filter(bandeja=self.bandeja).count())

    def test_sse_reconecta_con_last_event_id(self):
        self.postear(entrante(), id_evento="e1")
        ultimo = Cambio.objects.order_by("-pk").first().pk
        with override_settings(DJANGOM={**AJUSTES, "BANDEJA_SSE_MAX_SEGUNDOS": 0}):
            r = self.client.get(url("eventos"), {"desde": 0}, headers={"Last-Event-ID": str(ultimo)})
            self.assertNotIn("event: cambio", b"".join(r.streaming_content).decode())

    def test_sse_sin_cursor_arranca_de_lo_actual(self):
        self.postear(entrante(), id_evento="e1")
        with override_settings(DJANGOM={**AJUSTES, "BANDEJA_SSE_MAX_SEGUNDOS": 0}):
            r = self.client.get(url("eventos"))
            self.assertNotIn("event: cambio", b"".join(r.streaming_content).decode())

    def test_sse_apagado_deja_el_sondeo(self):
        c = self.conversacion()
        with override_settings(DJANGOM={**AJUSTES, "BANDEJA_SSE": False}):
            self.assertEqual(self.client.get(url("eventos")).status_code, 404)
            r = self.client.get(url("conversacion", c.pk))
        self.assertContains(r, 'data-bandeja-sse=""')
        self.assertContains(r, f'data-bandeja-cambios="{url("cambios")}"')

    def test_sse_pide_sesion_y_permiso(self):
        self.client.logout()
        self.assertEqual(self.client.get(url("eventos")).status_code, 302)
        self.client.force_login(self.sin_rol)
        self.assertEqual(self.client.get(url("eventos")).status_code, 403)

    def test_flujo_asincrono_igual_que_el_sincrono(self):
        self.postear(entrante(), id_evento="e1")

        async def juntar():
            return [parte async for parte in tiempo_real.flujo_asincrono(self.ana, 0)]

        with override_settings(DJANGOM={**AJUSTES, "BANDEJA_SSE_MAX_SEGUNDOS": 0}):
            partes = async_to_sync(juntar)()
            sincronas = list(tiempo_real.flujo(self.ana, 0))
        self.assertEqual(partes, sincronas)

    def test_la_vista_usa_el_flujo_asincrono_en_asgi(self):
        from django.test import AsyncRequestFactory

        from djangom.bandeja import vistas

        peticion = AsyncRequestFactory().get(url("eventos"))
        peticion.user = self.ana
        self.assertTrue(vistas.eventos(peticion).is_async)

    def test_flujo_da_latido_y_se_corta_solo(self):
        with (
            override_settings(DJANGOM={**AJUSTES, "BANDEJA_SSE_MAX_SEGUNDOS": 0.05, "BANDEJA_SSE_SEGUNDOS": 0.01}),
            mock.patch.object(tiempo_real, "LATIDO_SEGUNDOS", 0),
        ):
            partes = list(tiempo_real.flujo(self.ana, tiempo_real.cursor_actual(self.ana)))
        self.assertIn(": latido\n\n", partes)


class PushTests(Base):
    def suscribir(self, usuario, n=1):
        return SuscripcionPush.objects.create(usuario=usuario, endpoint=f"https://push.ejemplo.test/{n}", p256dh="k", auth="a")

    def test_apagado_sin_llaves(self):
        self.suscribir(self.ana)
        self.postear(entrante(), id_evento="e1")
        self.assertEqual(push.avisar(Mensaje.objects.get().pk), 0)

    def test_avisa_a_los_agentes_sin_el_texto_del_cliente(self):
        emisor = mock.Mock()
        self.suscribir(self.ana)
        self.suscribir(self.beto, 2)
        with override_settings(DJANGOM={**AJUSTES, "BANDEJA_PUSH_EMISOR": emisor}):
            self.postear(entrante(cuerpo="dato privado"), id_evento="e1")
        emisor.assert_called_once()
        suscripcion, carga = emisor.call_args.args
        self.assertEqual(suscripcion.usuario, self.ana, "beto no está en esta bandeja")
        self.assertNotIn("dato privado", json.dumps(carga))

    def test_asignada_solo_a_quien_atiende(self):
        emisor = mock.Mock()
        self.bandeja.agentes.add(self.beto)
        self.suscribir(self.ana)
        self.suscribir(self.beto, 2)
        c = self.conversacion(asignado_a=self.beto)
        m = Mensaje.objects.create(bandeja=self.bandeja, conversacion=c, direccion="entrante")
        with override_settings(DJANGOM={**AJUSTES, "BANDEJA_PUSH_EMISOR": emisor}):
            self.assertEqual(push.avisar(m.pk), 1)
        self.assertEqual(emisor.call_args.args[0].usuario, self.beto)

    def test_caducada_se_borra_y_una_falla_no_estorba(self):
        self.suscribir(self.ana)
        self.bandeja.agentes.add(self.beto)
        self.suscribir(self.beto, 2)
        fallas = {self.ana.pk: push.SuscripcionCaduca("410"), self.beto.pk: OSError("sin red")}

        def emisor(suscripcion, carga):
            raise fallas[suscripcion.usuario_id]

        self.postear(entrante(), id_evento="e1")
        with override_settings(DJANGOM={**AJUSTES, "BANDEJA_PUSH_EMISOR": emisor}), self.assertLogs(
            "djangom.bandeja.push", "ERROR"
        ):
            self.assertEqual(push.avisar(Mensaje.objects.get().pk), 0)
        self.assertEqual(list(SuscripcionPush.objects.values_list("usuario", flat=True)), [self.beto.pk])

    def test_el_emisor_real_traduce_410(self):
        import sys
        from types import SimpleNamespace

        class WebPushException(Exception):
            response = SimpleNamespace(status_code=410)

        falso = SimpleNamespace(WebPushException=WebPushException, webpush=mock.Mock(side_effect=WebPushException("gone")))
        s = self.suscribir(self.ana)
        with mock.patch.dict(sys.modules, {"pywebpush": falso}), self.assertRaises(push.SuscripcionCaduca):
            push.emisor_webpush(s, {"titulo": "x"})
        self.assertEqual(falso.webpush.call_args.kwargs["subscription_info"]["endpoint"], s.endpoint)

    def _pywebpush_falso(self):
        """Hace lo que pywebpush 2.x: manda el POST por `requests_session` si se lo dan."""
        from types import SimpleNamespace

        class WebPushException(Exception):
            def __init__(self, mensaje, response=None):
                super().__init__(mensaje)
                self.response = response

        respaldo = mock.Mock()

        def webpush(subscription_info, data, requests_session=None, timeout=None, **_):
            sesion = requests_session or respaldo
            respuesta = sesion.post(subscription_info["endpoint"], timeout=timeout, data=b"cifrado", headers={"TTL": "0"})
            if respuesta.status_code > 202:
                raise WebPushException("falló", response=respuesta)
            return respuesta

        return SimpleNamespace(WebPushException=WebPushException, webpush=webpush), respaldo

    def test_el_emisor_real_no_sale_a_la_red_interna(self):
        """Auditoría de seguridad run-1, 2026-11-15, djangom.bandeja.push.endpoint-sin-revision-ssrf-ciego: el POST
        de Web Push revisa la IP del endpoint al mandar y no conecta si no es pública (también si el DNS cambió desde
        la suscripción)."""
        import sys

        falso, respaldo = self._pywebpush_falso()
        s = self.suscribir(self.ana)
        for ips in (["10.0.0.5"], ["8.8.8.8", "127.0.0.1"], ["::ffff:192.168.0.1"]):
            with self.subTest(ips), mock.patch.dict(sys.modules, {"pywebpush": falso}), \
                    mock.patch("djangom.red.resolver", return_value=ips), \
                    mock.patch("socket.create_connection") as conectar, self.assertRaises(push.DestinoRechazado):  # fmt: skip
                push.emisor_webpush(s, {"titulo": "x"})
            conectar.assert_not_called()
        respaldo.post.assert_not_called()

    def test_el_emisor_real_conecta_a_la_ip_revisada(self):
        """Auditoría de seguridad run-1, 2026-11-15, djangom.bandeja.push.endpoint-sin-revision-ssrf-ciego: con IP
        pública la conexión va a esa IP (no se vuelve a resolver), y un 410 sigue marcando la suscripción caduca."""
        import sys

        falso, _ = self._pywebpush_falso()
        s = self.suscribir(self.ana)
        for estado in (201, 410):
            conexion = mock.Mock()
            conexion.getresponse.return_value = mock.Mock(status=estado, reason="", read=mock.Mock(return_value=b""),
                                                          getheaders=mock.Mock(return_value=[]))  # fmt: skip
            with self.subTest(estado), mock.patch.dict(sys.modules, {"pywebpush": falso}), \
                    mock.patch("djangom.red.resolver", return_value=["8.8.8.8"]), \
                    mock.patch("djangom.red.HTTPSFijo", return_value=conexion) as clase:  # fmt: skip
                if estado == 410:
                    with self.assertRaises(push.SuscripcionCaduca):
                        push.emisor_webpush(s, {"titulo": "x"})
                else:
                    push.emisor_webpush(s, {"titulo": "x"})
            clase.assert_called_once_with("push.ejemplo.test", "8.8.8.8", port=443, timeout=10)
            conexion.request.assert_called_once_with("POST", "/1", body=b"cifrado", headers={"TTL": "0"})
