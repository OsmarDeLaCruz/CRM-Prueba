"""La superficie pública de djangom.canal_web: cada prueba es un intento de abuso. La de XSS con Chrome está en
tests/test_canal_web_e2e.py."""

import json
import re
from pathlib import Path
from unittest import mock

from django.contrib.auth import get_user_model
from django.core import signing
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

import djangom.canal_web
from djangom.adjuntos import servicios as adjuntos
from djangom.adjuntos.models import Adjunto
from djangom.bandeja import canales, salida
from djangom.bandeja import servicios as bandeja_servicios
from djangom.bandeja.models import AdjuntoDeMensaje, Bandeja, Conversacion, EstadoEntrega, IdentidadDeCanal, Mensaje
from djangom.canal_web import publico, seguridad
from djangom.canal_web.models import VisitanteWeb
from djangom.contactos.models import Contacto

ORIGEN = "https://sitio.example"
AJUSTES = {"BANDEJA_EN_LINEA": True, "ADJUNTOS_MODELOS": ["djangom_bandeja.mensaje"]}
PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89"
    b"\x00\x00\x00\rIDATx\xdac\xf8\xcf\xc0\xf0\x1f\x00\x05\x00\x01\xff\xa7\xc1\xb2\xd5\x00\x00\x00\x00IEND\xaeB`\x82"
)
WIDGET = Path(djangom.canal_web.__file__).parent / "static" / "djangom" / "canal_web" / "widget.js"


def _empatar_prohibido(identidad):
    raise AssertionError("Un visitante no debe pasar por empatar.")


@override_settings(ROOT_URLCONF="tests.canal_web_urls", DJANGOM=AJUSTES)
class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.agente = get_user_model().objects.create_superuser("ana", password="x")
        cls.bandeja = Bandeja.objects.create(nombre="Sitio", canal="web", config={"origenes": [ORIGEN], "adjuntos": True})
        cls.otra = Bandeja.objects.create(nombre="Otro sitio", canal="web", config={"origenes": [ORIGEN]})

    def setUp(self):
        cache.clear()

    def url(self, ruta, *args, bandeja=None):
        return reverse(f"djangom_canal_web:{ruta}", args=[(bandeja or self.bandeja).clave, *args])

    def pedir(self, metodo, ruta, *args, ficha=None, origen=ORIGEN, bandeja=None, **extra):
        encabezados = {}
        if origen is not None:
            encabezados["Origin"] = origen
        if ficha is not None:
            encabezados["Authorization"] = f"Bearer {ficha}"
        return getattr(self.client, metodo)(self.url(ruta, *args, bandeja=bandeja), headers=encabezados, **extra)

    def abrir(self, **extra) -> str:
        r = self.pedir("post", "abrir", **extra)
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()["token"]

    def enviar(self, ficha, texto="Hola", **campos):
        with self.captureOnCommitCallbacks(execute=True):
            return self.pedir("post", "enviar", ficha=ficha, data=json.dumps({"texto": texto, **campos}),
                              content_type="application/json")  # fmt: skip

    def leer(self, ficha, **extra):
        r = self.pedir("get", "mensajes", ficha=ficha, **extra)
        self.assertEqual(r.status_code, 200, r.content)
        return r.json()["mensajes"]

    def subir(self, ficha, nombre="foto.png", contenido=PNG, tipo="image/png", **campos):
        archivo = SimpleUploadedFile(nombre, contenido, content_type=tipo)
        with self.captureOnCommitCallbacks(execute=True):
            return self.pedir("post", "archivo", ficha=ficha, data={"archivo": archivo, **campos})

    def conversacion_de(self, ficha) -> Conversacion:
        return publico.conversacion_de(self.bandeja, seguridad.leer_ficha(self.bandeja, ficha))


class OrigenTests(Base):
    def test_origen_falso_se_rechaza_sin_cors_en_todas_las_rutas(self):
        ficha = self.abrir()
        for origen in ("https://malo.example", "https://sitio.example.malo.com", "http://sitio.example",
                       "https://sitio.example:8443", "https://SITIO.example.", "null", ""):  # fmt: skip
            for metodo, ruta, args in (("post", "abrir", ()), ("post", "enviar", ()), ("get", "mensajes", ()),
                                       ("post", "archivo", ()), ("get", "descarga", (1,)), ("options", "enviar", ())):  # fmt: skip
                with self.subTest(origen=origen, ruta=ruta):
                    r = self.pedir(metodo, ruta, *args, ficha=ficha, origen=origen)
                    self.assertEqual(r.status_code, 403)
                    self.assertNotIn("Access-Control-Allow-Origin", r)

    def test_sin_origen_se_rechaza(self):
        self.assertEqual(self.pedir("post", "abrir", origen=None).status_code, 403)

    def test_origen_permitido_se_refleja_exacto_y_sin_credenciales(self):
        r = self.pedir("post", "abrir")
        self.assertEqual(r["Access-Control-Allow-Origin"], ORIGEN)
        self.assertEqual(r["Vary"], "Origin")
        self.assertNotIn("Access-Control-Allow-Credentials", r)
        self.assertEqual(r["Cache-Control"], "no-store")

    def test_preflight(self):
        r = self.pedir("options", "enviar")
        self.assertEqual(r.status_code, 204)
        self.assertEqual(r["Access-Control-Allow-Methods"], "POST, OPTIONS")
        self.assertIn("Authorization", r["Access-Control-Allow-Headers"])

    def test_el_origen_es_por_bandeja(self):
        ajena = Bandeja.objects.create(nombre="B", canal="web", config={"origenes": ["https://otro.example"]})
        self.assertEqual(self.pedir("post", "abrir", bandeja=ajena).status_code, 403)

    def test_sin_lista_o_con_comodin_no_entra_nadie(self):
        for config in ({}, {"origenes": []}, {"origenes": ["*"]}, {"origenes": "https://sitio.example"},
                       {"origenes": ["https://*.example"]}, {"origenes": [None, 3]}):  # fmt: skip
            ajena = Bandeja.objects.create(nombre="B", canal="web", config=config)
            with self.subTest(config=config):
                self.assertEqual(self.pedir("post", "abrir", bandeja=ajena).status_code, 403)

    def test_normalizar_origen(self):
        self.assertEqual(seguridad.normalizar_origen("https://Sitio.Example:443"), "https://sitio.example")
        self.assertEqual(seguridad.normalizar_origen("https://sitio.example:8443"), "https://sitio.example:8443")
        self.assertEqual(seguridad.normalizar_origen("http://localhost:8000"), "http://localhost:8000")
        malos = ("*", "https://*.x.com", "http://sitio.example", "https://x.com/", "https://x.com/a", "https://u:p@x.com",
                 "ftp://x.com", "x.com", "null", "", "https://x.com?a=1", "https://x.com#a", "https://x.com:abc", " https://x.com", None)  # fmt: skip
        for malo in malos:
            with self.subTest(malo=malo), self.assertRaises(ValidationError):
                seguridad.normalizar_origen(malo)

    def test_una_bandeja_de_otro_canal_o_inactiva_no_existe(self):
        canales.registrar(_CanalAjeno)
        self.addCleanup(canales.quitar, _CanalAjeno.slug)
        ajena = Bandeja.objects.create(nombre="B", canal="ajeno", config={"origenes": [ORIGEN]})
        apagada = Bandeja.objects.create(nombre="C", canal="web", activa=False, config={"origenes": [ORIGEN]})
        self.assertEqual(self.pedir("post", "abrir", bandeja=ajena).status_code, 404)
        self.assertEqual(self.pedir("post", "abrir", bandeja=apagada).status_code, 404)


class _CanalAjeno(canales.Canal):
    slug = "ajeno"


class FichaTests(Base):
    def test_abrir_no_escribe_nada_en_la_base(self):
        self.abrir()
        self.assertFalse(IdentidadDeCanal.objects.exists())
        self.assertFalse(VisitanteWeb.objects.exists())

    def test_sin_ficha_no_se_lee_ni_se_escribe(self):
        self.assertEqual(self.pedir("get", "mensajes").status_code, 401)
        r = self.pedir("post", "enviar", data="{}", content_type="application/json")
        self.assertEqual(r.status_code, 401)

    def test_ficha_alterada(self):
        ficha = self.abrir()
        self.enviar(ficha)
        cabeza, firma = ficha.rsplit(":", 1)
        for mala in (f"{cabeza}:{firma[:-1]}x", ficha + "x", f"x{ficha}", "basura", "a" * 600, "ñ"):
            with self.subTest(mala=mala[:12]):
                self.assertEqual(self.pedir("get", "mensajes", ficha=mala).status_code, 401)
                self.assertEqual(self.pedir("post", "abrir", ficha=mala).status_code, 401)

    def test_payload_cambiado_sin_la_firma(self):
        ficha_a, ficha_b = self.abrir(), self.abrir()
        self.enviar(ficha_a, "secreto")
        cuerpo_a = ficha_a.split(":")[0]
        forjada = ":".join([cuerpo_a, *ficha_b.split(":")[1:]])
        self.assertEqual(self.pedir("get", "mensajes", ficha=forjada).status_code, 401)

    def test_firmada_con_otra_llave_o_sal(self):
        datos = signing.loads(self.abrir(), salt=seguridad.SAL_FICHA)
        for mala in (signing.dumps(datos, salt="otra"), signing.dumps(datos, key="otra", salt=seguridad.SAL_FICHA)):
            self.assertEqual(self.pedir("get", "mensajes", ficha=mala).status_code, 401)

    def test_ficha_vencida(self):
        ficha = self.abrir()
        self.enviar(ficha, "Hola")
        self.assertEqual(self.pedir("get", "mensajes", ficha=ficha).status_code, 200)
        import time

        despues = time.time() + 168 * 3600 + 1
        with mock.patch("django.core.signing.time.time", return_value=despues):
            self.assertEqual(self.pedir("get", "mensajes", ficha=ficha).status_code, 401)
            self.assertEqual(self.pedir("post", "abrir", ficha=ficha).status_code, 401)
            r = self.pedir("post", "enviar", ficha=ficha, data='{"texto":"x"}', content_type="application/json")
            self.assertEqual(r.status_code, 401)

    def test_reanudar_no_alarga_la_ficha(self):
        ficha = self.abrir()
        r = self.pedir("post", "abrir", ficha=ficha)
        self.assertEqual((r.json()["token"], r.json()["reanudada"]), (ficha, True))

    def test_la_ficha_es_solo_por_encabezado(self):
        ficha = self.abrir()
        r = self.client.get(self.url("mensajes"), {"token": ficha, "ficha": ficha}, headers={"Origin": ORIGEN})
        self.assertEqual(r.status_code, 401)

    def test_ficha_de_otra_bandeja(self):
        ficha = self.abrir(bandeja=self.otra)
        self.assertEqual(self.pedir("get", "mensajes", ficha=ficha).status_code, 401)

    def test_ficha_de_a_no_lee_lo_de_b(self):
        a, b = self.abrir(), self.abrir()
        self.enviar(a, "de A")
        self.enviar(b, "de B")
        self.assertEqual([m["cuerpo"] for m in self.leer(a)], ["de A"])
        self.assertEqual([m["cuerpo"] for m in self.leer(b)], ["de B"])
        id_b = self.conversacion_de(b).pk
        # Ningún parámetro cambia de quién es la lectura.
        for params in ({"conversacion": id_b}, {"id": id_b}, {"conversacion_id": id_b}, {"desde": -999}):
            r = self.pedir("get", "mensajes", ficha=a, data=params)
            self.assertEqual([m["cuerpo"] for m in r.json()["mensajes"]], ["de A"])

    def test_ficha_de_a_no_descarga_lo_de_b(self):
        a, b = self.abrir(), self.abrir()
        self.enviar(a, "de A")
        r = self.subir(b)
        pk = r.json()["mensaje"]["archivos"][0]["id"]
        self.assertEqual(self.pedir("get", "descarga", pk, ficha=b).status_code, 200)
        self.assertEqual(self.pedir("get", "descarga", pk, ficha=a).status_code, 404)

    def test_a_no_ocupa_las_claves_de_b(self):
        a, b = self.abrir(), self.abrir()
        self.assertEqual(self.enviar(a, "de A", clave="misma-clave").status_code, 201)
        self.assertEqual(self.enviar(b, "de B", clave="misma-clave").status_code, 201)
        self.assertEqual([m["cuerpo"] for m in self.leer(b)], ["de B"])

    def test_reintento_con_la_misma_clave_no_duplica(self):
        ficha = self.abrir()
        uno = self.enviar(ficha, "Hola", clave="clave-1234").json()["mensaje"]
        dos = self.enviar(ficha, "Hola", clave="clave-1234").json()["mensaje"]
        self.assertEqual(uno["id"], dos["id"])
        self.assertEqual(Mensaje.objects.count(), 1)

    def test_revocado_pierde_el_acceso(self):
        ficha = self.abrir()
        self.enviar(ficha)
        visitante = VisitanteWeb.objects.get()
        bandeja_visible = self.pedir("get", "mensajes", ficha=ficha)
        self.assertEqual(bandeja_visible.status_code, 200)
        from djangom.canal_web import servicios

        servicios.revocar(self.agente, visitante)
        self.assertEqual(self.pedir("get", "mensajes", ficha=ficha).status_code, 401)
        self.assertEqual(self.pedir("post", "abrir", ficha=ficha).status_code, 401)


class LecturaTests(Base):
    def test_nota_interna_y_sistema_no_salen(self):
        ficha = self.abrir()
        self.enviar(ficha, "Hola", correo="yo@ejemplo.com")
        c = self.conversacion_de(ficha)
        bandeja_servicios.anotar(self.agente, c, "nota-secreta")
        with self.captureOnCommitCallbacks(execute=True):
            bandeja_servicios.responder(self.agente, c, "respuesta")
        r = self.pedir("get", "mensajes", ficha=ficha)
        self.assertNotIn("nota-secreta", r.content.decode())
        self.assertNotIn("Sin verificar", r.content.decode())
        self.assertEqual([m["cuerpo"] for m in r.json()["mensajes"]], ["Hola", "respuesta"])

    def test_el_archivo_de_una_nota_no_se_descarga(self):
        ficha = self.abrir()
        self.enviar(ficha)
        c = self.conversacion_de(ficha)
        nota = bandeja_servicios.anotar(self.agente, c, "nota")
        adjunto = adjuntos.subir(nota, SimpleUploadedFile("interno.png", PNG, content_type="image/png"))
        self.assertEqual(self.pedir("get", "descarga", adjunto.pk, ficha=ficha).status_code, 404)

    def test_saliente_fallido_no_sale(self):
        ficha = self.abrir()
        self.enviar(ficha)
        c = self.conversacion_de(ficha)
        Mensaje.objects.create(bandeja=self.bandeja, conversacion=c, direccion="saliente", cuerpo="roto",
                               estado=EstadoEntrega.FALLIDO, error="detalle interno")  # fmt: skip
        self.assertEqual([m["cuerpo"] for m in self.leer(ficha)], ["Hola"])

    def test_solo_salen_los_campos_publicos(self):
        ficha = self.abrir()
        self.enviar(ficha)
        c = self.conversacion_de(ficha)
        with self.captureOnCommitCallbacks(execute=True):
            bandeja_servicios.responder(self.agente, c, "respuesta")
        [_, respuesta] = self.leer(ficha)
        self.assertEqual(set(respuesta), {"id", "de", "tipo", "cuerpo", "momento", "archivos"})
        self.assertEqual(respuesta["de"], "equipo")

    def test_desde_solo_trae_lo_nuevo(self):
        ficha = self.abrir()
        uno = self.enviar(ficha, "uno").json()["mensaje"]["id"]
        self.enviar(ficha, "dos")
        filas = self.pedir("get", "mensajes", ficha=ficha, data={"desde": uno}).json()["mensajes"]
        self.assertEqual([m["cuerpo"] for m in filas], ["dos"])

    def test_el_agente_le_puede_mandar_archivo_y_el_visitante_lo_baja(self):
        ficha = self.abrir()
        self.enviar(ficha)
        c = self.conversacion_de(ficha)
        archivo = SimpleUploadedFile("guia.png", PNG, content_type="image/png")
        with self.captureOnCommitCallbacks(execute=True):
            bandeja_servicios.responder(self.agente, c, "", archivos=[archivo])
        [_, respuesta] = self.leer(ficha)
        pk = respuesta["archivos"][0]["id"]
        r = self.pedir("get", "descarga", pk, ficha=ficha)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(b"".join(r.streaming_content), PNG)
        self.assertIn("attachment", r["Content-Disposition"])
        self.assertEqual(r["X-Content-Type-Options"], "nosniff")
        self.assertIn("sandbox", r["Content-Security-Policy"])


class EnvioTests(Base):
    def test_el_mensaje_entra_contaminado_y_publica_para_automatizaciones(self):
        from djangom.acciones.models import Evento

        ficha = self.abrir()
        self.assertEqual(self.enviar(ficha, "Hola").status_code, 201)
        m = Mensaje.objects.get()
        self.assertTrue(m.contaminado)
        self.assertEqual(m.direccion, "entrante")
        self.assertTrue(Evento.objects.filter(nombre="bandeja.mensaje_recibido", datos__contaminado=True).exists())
        self.assertEqual(self.conversacion_de(ficha).sin_leer, 1)

    def test_el_html_se_guarda_tal_cual_y_sale_como_json(self):
        ficha = self.abrir()
        trampa = "<script>alert(1)</script>"
        self.enviar(ficha, trampa)
        r = self.pedir("get", "mensajes", ficha=ficha)
        self.assertEqual(r["Content-Type"], "application/json")
        self.assertEqual(r.json()["mensajes"][0]["cuerpo"], trampa)

    def test_tamano_de_mensaje(self):
        ficha = self.abrir()
        self.assertEqual(self.enviar(ficha, "x" * 4000).status_code, 201)
        self.assertEqual(self.enviar(ficha, "x" * 4001).status_code, 413)
        self.assertEqual(Mensaje.objects.count(), 1)

    def test_tamano_de_mensaje_configurable_no_pasa_de_la_capacidad(self):
        with override_settings(DJANGOM={**AJUSTES, "CANAL_WEB_MAX_CARACTERES": 10}):
            self.assertEqual(self.enviar(self.abrir(), "x" * 11).status_code, 413)
        with override_settings(DJANGOM={**AJUSTES, "CANAL_WEB_MAX_CARACTERES": 999999}):
            self.assertEqual(self.enviar(self.abrir(), "x" * 4001).status_code, 413)

    def test_cuerpo_enorme_se_corta_antes_de_leerlo(self):
        ficha = self.abrir()
        cuerpo = json.dumps({"texto": "x" * (70 * 1024)})
        r = self.pedir("post", "enviar", ficha=ficha, data=cuerpo, content_type="application/json")
        self.assertEqual(r.status_code, 413)

    def test_entradas_malformadas(self):
        ficha = self.abrir()
        for cuerpo, tipo in (("no json", "application/json"), ("[1]", "application/json"), ('{"texto": {"a": 1}}', "application/json"),
                             ('{"texto": "x", "correo": 3}', "application/json"), ('{"texto": "x", "clave": ["a"]}', "application/json"),
                             ("[" * 20000, "application/json"), ('{"texto": "x"}', "text/plain"), ('{"texto": "   "}', "application/json"),
                             ('{"texto": "x", "clave": "../../a"}', "application/json"), ('{"texto": "\\u0000"}', "application/json")):  # fmt: skip
            with self.subTest(cuerpo=cuerpo[:30]):
                r = self.pedir("post", "enviar", ficha=ficha, data=cuerpo, content_type=tipo)
                self.assertEqual(r.status_code, 400, r.content)
        self.assertEqual(Mensaje.objects.count(), 0)

    def test_metodo_incorrecto(self):
        self.assertEqual(self.pedir("get", "enviar", ficha=self.abrir()).status_code, 405)

    def test_el_cliente_no_fija_momento_ni_direccion(self):
        ficha = self.abrir()
        self.enviar(ficha, "Hola", momento="2001-01-01T00:00:00Z", direccion="nota", por_bot=True, tipo="plantilla")
        m = Mensaje.objects.get()
        self.assertEqual((m.direccion, m.tipo, m.por_bot), ("entrante", "texto", False))
        self.assertGreater(m.momento.year, 2001)

    def test_por_el_webhook_generico_no_entra_nada(self):
        cuerpo = json.dumps({"entradas": [{"id_externo": "x", "id_identidad": "v", "cuerpo": "falso"}]})
        r = self.client.post(reverse("djangom_bandeja:webhook", args=[self.bandeja.clave]), cuerpo,
                             content_type="application/json")  # fmt: skip
        self.assertEqual(r.status_code, 401)
        self.assertFalse(Mensaje.objects.exists())


class TasaTests(Base):
    def test_tope_por_ficha(self):
        ajustes = {**AJUSTES, "CANAL_WEB_TOPES": {"enviar": {"ficha": 2, "ip": 100}}}
        with override_settings(DJANGOM=ajustes), mock.patch.object(seguridad, "_ahora", return_value=6000.0):
            ficha = self.abrir()
            self.assertEqual(self.enviar(ficha, "1").status_code, 201)
            self.assertEqual(self.enviar(ficha, "2").status_code, 201)
            r = self.enviar(ficha, "3")
            self.assertEqual(r.status_code, 429)
            self.assertEqual(r["Retry-After"], "61")
            self.assertEqual(r["Access-Control-Allow-Origin"], ORIGEN)
            # Otra ficha, misma IP: sigue.
            self.assertEqual(self.enviar(self.abrir(), "4").status_code, 201)
        self.assertEqual(Mensaje.objects.count(), 3)

    def test_tope_por_ip_cruza_fichas_y_no_se_esquiva_con_forwarded_for(self):
        ajustes = {**AJUSTES, "CANAL_WEB_TOPES": {"abrir": {"ip": 2}}}
        with override_settings(DJANGOM=ajustes), mock.patch.object(seguridad, "_ahora", return_value=6000.0):
            self.abrir()
            self.abrir()
            r = self.client.post(self.url("abrir"), headers={"Origin": ORIGEN, "X-Forwarded-For": "9.9.9.9"})
            self.assertEqual(r.status_code, 429)
            # Otra IP de verdad sí pasa.
            r = self.client.post(self.url("abrir"), headers={"Origin": ORIGEN}, REMOTE_ADDR="10.0.0.9")
            self.assertEqual(r.status_code, 200)

    def test_la_ventana_se_renueva(self):
        ajustes = {**AJUSTES, "CANAL_WEB_TOPES": {"abrir": {"ip": 1}}}
        with override_settings(DJANGOM=ajustes), mock.patch.object(seguridad, "_ahora", return_value=6000.0) as reloj:
            self.abrir()
            self.assertEqual(self.pedir("post", "abrir").status_code, 429)
            reloj.return_value = 6060.0
            self.abrir()

    def test_tope_ip_antes_de_validar_ficha(self):
        ajustes = {**AJUSTES, "CANAL_WEB_TOPES": {"leer": {"ip": 1}}}
        with override_settings(DJANGOM=ajustes), mock.patch.object(seguridad, "_ahora", return_value=6000.0):
            self.assertEqual(self.pedir("get", "mensajes", ficha="basura").status_code, 401)
            self.assertEqual(self.pedir("get", "mensajes", ficha="basura").status_code, 429)

    def test_cache_caida_cierra_el_paso(self):
        with mock.patch.object(seguridad.cache, "add", side_effect=OSError("sin caché")):
            self.assertEqual(self.pedir("post", "abrir").status_code, 503)


class ArchivoTests(Base):
    def test_sube_y_queda_listo_sin_url(self):
        ficha = self.abrir()
        r = self.subir(ficha, texto="mira")
        self.assertEqual(r.status_code, 201, r.content)
        cuerpo = r.json()["mensaje"]
        self.assertEqual((cuerpo["tipo"], cuerpo["cuerpo"], cuerpo["archivos"][0]["nombre"]), ("imagen", "mira", "foto.png"))
        fila = AdjuntoDeMensaje.objects.get()
        self.assertEqual((fila.estado, fila.url_externa, fila.id_externo), ("listo", "", ""))
        self.assertIsNotNone(fila.adjunto)

    def test_apagado_por_defecto(self):
        ficha = self.abrir(bandeja=self.otra)
        archivo = SimpleUploadedFile("foto.png", PNG, content_type="image/png")
        r = self.pedir("post", "archivo", ficha=ficha, bandeja=self.otra, data={"archivo": archivo})
        self.assertEqual(r.status_code, 403)
        self.assertEqual(Adjunto.objects.count(), 0)

    @override_settings(DJANGOM={**AJUSTES, "CANAL_WEB_TOPES": {"archivo": {"ficha": 100}}})
    def test_validadores_de_adjuntos(self):
        ficha = self.abrir()
        for nombre, contenido, tipo in (
            ("x.exe", b"MZ\x90\x00", "application/octet-stream"),
            ("x.pdf", b"<html><script>alert(1)</script></html>", "application/pdf"),
            ("x.png", b"<svg onload=alert(1)>", "image/png"),
            ("x.svg", b"<svg onload=alert(1)>", "image/svg+xml"),
            ("x.html", b"<script>alert(1)</script>", "text/html"),
            ("x.zip", b"PK\x03\x04aaaaaaaaaaaaaaaa", "application/zip"),  # lo admite adjuntos, este canal no
            ("x.png", b"", "image/png"),
        ):  # fmt: skip
            with self.subTest(nombre=nombre, contenido=contenido[:8]):
                r = self.subir(ficha, nombre=nombre, contenido=contenido, tipo=tipo)
                self.assertIn(r.status_code, (400,), r.content)
        self.assertEqual(Adjunto.objects.count(), 0)
        self.assertEqual(Mensaje.objects.count(), 0)

    def test_nombre_con_ruta_se_limpia(self):
        r = self.subir(self.abrir(), nombre="../../etc/foto.png")
        self.assertEqual(r.json()["mensaje"]["archivos"][0]["nombre"], "foto.png")

    def test_tope_de_tamano(self):
        ficha = self.abrir()
        with override_settings(DJANGOM={**AJUSTES, "CANAL_WEB_ADJUNTO_MAX_MB": 0.0001}):
            self.assertEqual(self.subir(ficha, contenido=PNG + b"\0" * 2000).status_code, 413)
        self.assertEqual(Adjunto.objects.count(), 0)

    def test_content_length_enorme_no_se_parsea(self):
        ficha = self.abrir()
        with override_settings(DJANGOM={**AJUSTES, "CANAL_WEB_ADJUNTO_MAX_MB": 0.0001}):
            contenido = PNG + b"\0" * (70 * 1024)
            with mock.patch("django.http.request.HttpRequest._load_post_and_files") as parsear:
                self.assertEqual(self.subir(ficha, contenido=contenido).status_code, 413)
                parsear.assert_not_called()

    def test_sin_archivo_o_con_dos(self):
        ficha = self.abrir()
        self.assertEqual(self.pedir("post", "archivo", ficha=ficha, data={"texto": "x"}).status_code, 400)
        dos = [SimpleUploadedFile(n, PNG, content_type="image/png") for n in ("a.png", "b.png")]
        self.assertEqual(self.pedir("post", "archivo", ficha=ficha, data={"archivo": dos}).status_code, 400)

    def test_tope_de_tasa_de_archivos(self):
        ajustes = {**AJUSTES, "CANAL_WEB_TOPES": {"archivo": {"ficha": 1, "ip": 100}}}
        with override_settings(DJANGOM=ajustes), mock.patch.object(seguridad, "_ahora", return_value=6000.0):
            ficha = self.abrir()
            self.assertEqual(self.subir(ficha).status_code, 201)
            self.assertEqual(self.subir(ficha).status_code, 429)


class SinSsrfTests(Base):
    def test_el_canal_no_descarga_y_el_cliente_no_da_urls(self):
        ficha = self.abrir()
        with mock.patch.object(salida, "descargar_adjuntos") as baja:
            self.enviar(ficha, "http://169.254.169.254/latest/meta-data/", url="http://169.254.169.254/", adjuntos=[{"url": "http://x"}])
            baja.assert_not_called()
        self.assertFalse(AdjuntoDeMensaje.objects.exists())
        with self.assertRaises(ValueError):
            canales.obtener("web").descargar_adjunto(None)

    def test_el_codigo_publico_no_abre_conexiones(self):
        raiz = WIDGET.parents[3]
        for archivo in raiz.glob("*.py"):
            self.assertNotRegex(archivo.read_text(), r"\b(httpx|requests|urllib\.request|urlopen|socket)\b", archivo.name)


class CorreoTests(Base):
    @classmethod
    def setUpTestData(cls):
        super().setUpTestData()
        cls.cliente = Contacto.objects.create(nombre="Cliente Real", correo="cliente@ejemplo.com", telefono="+523312345678")

    def test_correo_de_un_cliente_no_enlaza(self):
        ficha = self.abrir()
        self.assertEqual(self.enviar(ficha, "Hola", correo="cliente@ejemplo.com").status_code, 201)
        identidad = IdentidadDeCanal.objects.get()
        self.assertIsNone(identidad.contacto)
        self.assertEqual(identidad.correo, "")
        self.assertEqual(identidad.telefono, "")
        self.assertEqual(VisitanteWeb.objects.get().correo_declarado, "cliente@ejemplo.com")
        # Mandarlo otra vez, o en otro mensaje, tampoco.
        self.enviar(ficha, "Soy yo", correo="CLIENTE@ejemplo.com")
        identidad.refresh_from_db()
        self.assertIsNone(identidad.contacto)

    def test_no_pasa_por_empatar_ni_el_del_proyecto(self):
        with override_settings(DJANGOM={**AJUSTES, "BANDEJA_EMPATAR": _empatar_prohibido}):
            self.assertEqual(self.enviar(self.abrir(), "Hola", correo="cliente@ejemplo.com").status_code, 201)
            self.assertEqual(self.subir_archivo().status_code, 201)

    def subir_archivo(self):
        archivo = SimpleUploadedFile("foto.png", PNG, content_type="image/png")
        with self.captureOnCommitCallbacks(execute=True):
            return self.pedir("post", "archivo", ficha=self.abrir(), data={"archivo": archivo})

    def test_no_lee_lo_del_cliente(self):
        """Hay una conversación real del cliente con su correo: el visitante que dice ser él no la ve ni la toca."""
        identidad = IdentidadDeCanal.objects.create(bandeja=self.bandeja, id_externo="real", contacto=self.cliente,
                                                    correo="cliente@ejemplo.com")  # fmt: skip
        real = Conversacion.objects.create(bandeja=self.bandeja, identidad=identidad)
        Mensaje.objects.create(bandeja=self.bandeja, conversacion=real, direccion="entrante", cuerpo="mi saldo es secreto")
        ficha = self.abrir()
        self.enviar(ficha, "Hola", correo="cliente@ejemplo.com")
        self.assertEqual([m["cuerpo"] for m in self.leer(ficha)], ["Hola"])
        self.assertEqual(real.mensajes.count(), 1)
        self.assertNotEqual(self.conversacion_de(ficha).pk, real.pk)

    def test_ligado_por_una_persona_tampoco_le_da_nada_del_contacto(self):
        ficha = self.abrir()
        self.enviar(ficha, "Hola")
        identidad = IdentidadDeCanal.objects.get()
        bandeja_servicios.ligar_contacto(self.agente, identidad, self.cliente)
        contenido = self.pedir("get", "mensajes", ficha=ficha).content.decode()
        self.assertNotIn("Cliente Real", contenido)
        self.assertNotIn("cliente@ejemplo.com", contenido)

    def test_correo_invalido(self):
        ficha = self.abrir()
        self.assertEqual(self.enviar(ficha, "Hola", correo="no es correo").status_code, 400)
        self.assertEqual(self.enviar(ficha, "Hola", correo="a@b.co\r\nBcc: x@y.co").status_code, 400)
        self.assertFalse(Mensaje.objects.exists())

    def test_el_agente_lo_ve_marcado_sin_verificar(self):
        self.enviar(self.abrir(), "Hola", correo="yo@ejemplo.com")
        sistema = Mensaje.objects.get(direccion="sistema")
        self.assertIn("Sin verificar", sistema.cuerpo)
        self.assertTrue(sistema.contaminado)


class CapacidadesTests(Base):
    def test_sin_ventana_sin_plantillas_sin_iniciar(self):
        c = canales.obtener("web").capacidades
        self.assertIsNone(c.ventana_horas)
        self.assertFalse(c.plantillas)
        self.assertFalse(c.iniciar_conversacion)
        self.enviar(self.abrir(), "Hola")
        opciones = bandeja_servicios.opciones_de_envio(Conversacion.objects.get())
        self.assertTrue(opciones["ventana"]["abierta"])
        self.assertTrue(opciones["puede_escribir"])
        self.assertEqual(opciones["plantillas"], [])

    def test_plantilla_rechazada(self):
        self.enviar(self.abrir(), "Hola")
        with self.assertRaises(canales.CapacidadAusente):
            bandeja_servicios.responder(self.agente, Conversacion.objects.get(), plantilla={"nombre": "x"})

    def test_responder_pasa_por_la_salida(self):
        self.enviar(self.abrir(), "Hola")
        with self.captureOnCommitCallbacks(execute=True):
            m = bandeja_servicios.responder(self.agente, Conversacion.objects.get(), "Claro")
        m.refresh_from_db()
        self.assertEqual(m.estado, EstadoEntrega.ENVIADO)

    def test_ping(self):
        self.assertTrue(canales.obtener("web").ping(self.bandeja).ok)
        self.assertFalse(canales.obtener("web").ping(Bandeja(nombre="X", canal="web")).ok)


class WidgetEstaticoTests(Base):
    def test_sin_sumideros_de_html_ni_eval(self):
        codigo = WIDGET.read_text()
        for prohibido in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function",
                          "setAttribute(\"style\"", "createElement(\"style\"", "srcdoc", "import("):  # fmt: skip
            self.assertNotIn(prohibido, codigo)

    def test_no_manda_cookies_ni_ficha_en_url(self):
        codigo = WIDGET.read_text()
        self.assertIn('credentials: "omit"', codigo)
        self.assertIsNone(re.search(r"[?&](token|ficha)=", codigo))

    def test_sin_marca(self):
        self.assertNotRegex(WIDGET.read_text().lower(), r"hatch|djangom\.com|powered")
