"""djangom.sinconexion en el servidor: `@idempotente` (repetir, otro cuerpo, otro usuario, concurrencia con hilos en la
base «hilos», que en Postgres espera candados de verdad), manifiesto, service worker y SINCONEXION_PAGINAS. Nuevo, en
incubación: sin hallazgo de origen todavía (primer consumidor: captura en campo sin señal)."""

import json
import threading
from datetime import timedelta
from unittest import skipUnless

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connections
from django.http import JsonResponse
from django.template import Context, Template
from django.test import Client, RequestFactory, TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from djangom.sinconexion import Idempotente, idempotente
from djangom.sinconexion.models import Envio
from tests.app_prueba.models import Nota
from tests.test_bandeja_hilos import TodoAHilos  # noqa: F401 - el router de las pruebas con hilos
from tests.test_folios import _admite_hilos

User = get_user_model()
CLAVE = "0f9c3a5e-1d2b-4c6a-9e8f-123456789abc"
AJUSTES = {"SINCONEXION_PAGINAS": "tests.sinconexion_urls.paginas", "SINCONEXION_VERSION": "v1"}


def cabeceras(clave=CLAVE, **extra):
    return {"X-DM-Clave": clave, "X-Requested-With": "XMLHttpRequest", **extra}


@override_settings(ROOT_URLCONF="tests.sinconexion_urls", DJANGOM=AJUSTES)
class IdempotenteTests(TestCase):
    def setUp(self):
        self.ana = User.objects.create_user("ana", password="x")
        self.beto = User.objects.create_user("beto", password="x")
        self.cliente = Client()
        self.cliente.force_login(self.ana)

    def post(self, datos, cliente=None, **extra):
        return (cliente or self.cliente).post("/sc/captura/", datos, headers=cabeceras(**extra))

    def test_repetir_la_clave_no_vuelve_a_correr_la_vista(self):
        foto = SimpleUploadedFile("f.jpg", b"\xff\xd8" + b"x" * 100, content_type="image/jpeg")
        primera = self.post({"titulo": "Uno", "foto": foto})
        foto.seek(0)
        segunda = self.post({"titulo": "Uno", "foto": foto, "csrfmiddlewaretoken": "otro-token"})
        self.assertEqual(primera.status_code, 200)
        self.assertEqual(primera["X-DM-Envio"], "hecho")  # la marca que confirma el envío al cliente
        self.assertEqual(segunda.status_code, 200)
        self.assertEqual(segunda["X-DM-Envio"], "repetido")
        self.assertEqual(json.loads(segunda.content), json.loads(primera.content))
        self.assertEqual(Nota.objects.count(), 1)
        envio = Envio.objects.get()
        self.assertEqual((envio.estado, envio.codigo, envio.usuario), (Envio.Estado.HECHO, 200, self.ana))
        self.assertEqual(Nota.objects.get().telefono, CLAVE[:40])  # clave_de(request) llega a la vista

    def test_otro_cuerpo_con_la_misma_clave_es_409(self):
        self.post({"titulo": "Uno"})
        respuesta = self.post({"titulo": "Dos"})
        self.assertEqual(respuesta.status_code, 409)
        self.assertEqual(respuesta["X-DM-Envio"], "conflicto")
        self.assertEqual(Nota.objects.count(), 1)

    def test_otro_archivo_con_la_misma_clave_es_409(self):
        self.post({"titulo": "Uno", "foto": SimpleUploadedFile("f.jpg", b"aaa")})
        respuesta = self.post({"titulo": "Uno", "foto": SimpleUploadedFile("f.jpg", b"bbb")})
        self.assertEqual(respuesta.status_code, 409)

    def test_otro_usuario_con_la_misma_clave_es_409(self):
        self.post({"titulo": "Uno"})
        otro = Client()
        otro.force_login(self.beto)
        respuesta = self.post({"titulo": "Uno"}, cliente=otro)
        self.assertEqual(respuesta.status_code, 409)
        self.assertEqual(Nota.objects.count(), 1)

    def test_el_pendiente_de_otra_persona_espera_a_su_autor(self):
        respuesta = self.post({"titulo": "Uno"}, **{"X-DM-Usuario": str(self.beto.pk)})
        self.assertEqual(respuesta.status_code, 409)
        self.assertEqual(respuesta["X-DM-Envio"], "otra-persona")
        self.assertFalse(Envio.objects.exists())

    def test_un_400_suelta_la_clave_para_corregir(self):
        malo = self.post({"titulo": "malo"})
        self.assertEqual(malo.status_code, 400)
        self.assertIn("titulo", json.loads(malo.content)["errores"])
        self.assertNotIn("X-DM-Envio", malo)  # un 400 no confirma nada
        self.assertFalse(Envio.objects.exists())
        bueno = self.post({"titulo": "Corregido"})
        self.assertEqual(bueno.status_code, 200)
        self.assertEqual(Nota.objects.get().texto, "Corregido")

    def test_sin_clave_o_sin_sesion_corre_como_siempre(self):
        self.cliente.post("/sc/captura/", {"titulo": "Uno"}, headers={"X-Requested-With": "XMLHttpRequest"})
        self.cliente.post("/sc/captura/", {"titulo": "Uno"}, headers={"X-Requested-With": "XMLHttpRequest"})
        self.assertEqual(Nota.objects.count(), 2)
        anonimo = Client().post("/sc/captura/", {"titulo": "Uno"}, headers=cabeceras())
        self.assertEqual(anonimo.status_code, 401)
        self.assertFalse(Envio.objects.exists())

    def test_clave_invalida(self):
        self.assertEqual(self.post({"titulo": "Uno"}, clave="no valida!").status_code, 400)

    def test_una_reserva_viva_responde_503_y_una_vencida_se_retoma(self):
        envio = Envio.objects.create(clave=CLAVE, usuario=self.ana, ruta="/sc/captura/", huella="x")
        from djangom.sinconexion.idempotencia import huella

        peticion = RequestFactory().post("/sc/captura/", {"titulo": "Uno"})
        Envio.objects.filter(pk=envio.pk).update(huella=huella(peticion))
        viva = self.post({"titulo": "Uno"})
        self.assertEqual((viva.status_code, viva["Retry-After"]), (503, "3"))
        Envio.objects.filter(pk=envio.pk).update(actualizado="2000-01-01T00:00:00Z")
        self.assertEqual(self.post({"titulo": "Uno"}).status_code, 200)
        self.assertEqual(Nota.objects.count(), 1)

    def test_una_excepcion_suelta_la_clave(self):
        @idempotente
        def truena(request):
            raise RuntimeError("falla")

        peticion = RequestFactory().post("/x/", {"a": "1"}, headers={"X-DM-Clave": CLAVE})
        peticion.user = self.ana
        with self.assertRaises(RuntimeError):
            truena(peticion)
        self.assertFalse(Envio.objects.exists())

    def peticion(self, ruta="/x/", datos=None, **extra):
        peticion = RequestFactory().post(ruta, datos if datos is not None else {"a": "1"},
                                         headers={"X-DM-Clave": CLAVE}, **extra)  # fmt: skip
        peticion.user = self.ana
        return peticion

    def test_un_400_sin_excepcion_revierte_lo_que_escribio_la_vista(self):
        """Hallazgo de revisión: con un 4xx sin excepción se hacía commit de lo escrito y se soltaba la clave; el
        reintento volvía a escribirlo."""
        from django.http import JsonResponse

        @idempotente
        def a_medias(request):
            Nota.objects.create(texto="a medias")
            return JsonResponse({"ok": False}, status=400)

        for _ in range(2):
            self.assertEqual(a_medias(self.peticion()).status_code, 400)
        self.assertFalse(Nota.objects.exists())
        self.assertFalse(Envio.objects.exists())

    def test_template_response_sin_renderizar_se_guarda_y_se_repite(self):
        """Hallazgo de revisión: `respuesta.content` de un TemplateResponse sin renderizar tronaba."""
        from django.template import engines
        from django.template.response import TemplateResponse

        @idempotente
        def pagina(request):
            Nota.objects.create(texto="una")
            return TemplateResponse(request, engines["django"].from_string("<p>{{ n }}</p>"), {"n": 7})

        primera = pagina(self.peticion())
        segunda = pagina(self.peticion())
        self.assertEqual((primera.status_code, primera.content), (200, b"<p>7</p>"))
        # El cliente solo lee el JSON: un cuerpo HTML no se guarda (bloqueo 8 del consejo, guardar menos en claro).
        self.assertEqual((segunda["X-DM-Envio"], segunda.content), ("repetido", b""))
        self.assertEqual(Envio.objects.get().cuerpo, "")
        self.assertEqual(Nota.objects.count(), 1)

    def test_una_redireccion_llega_a_la_cola_como_json_con_su_destino(self):
        """Bloqueo del consejo: un 3xx quedaba hecho en el servidor, pero fetch seguía la redirección, la respuesta
        final ya no traía X-DM-Envio y el cliente reintentaba para siempre (cada vez con el 3xx guardado)."""
        from django.shortcuts import redirect

        @idempotente
        def redirige(request):
            Nota.objects.create(texto="r")
            return redirect("/sc/ficha/1/")

        primera = redirige(self.peticion())
        segunda = redirige(self.peticion())
        esperado = {"ok": True, "redirigir": "/sc/ficha/1/"}
        self.assertEqual((primera.status_code, primera["X-DM-Envio"]), (200, "hecho"))
        self.assertEqual(json.loads(primera.content), esperado)
        self.assertEqual((segunda.status_code, segunda["X-DM-Envio"]), (200, "repetido"))
        self.assertEqual(json.loads(segunda.content), esperado)
        self.assertNotIn("Location", segunda)
        self.assertEqual(Nota.objects.count(), 1)
        sin_clave = RequestFactory().post("/x/", {"a": "1"})
        sin_clave.user = self.ana
        self.assertEqual(redirige(sin_clave).status_code, 302)  # fuera de la cola, la redirección es la de siempre

    def test_si_otro_proceso_retomo_la_reserva_la_vista_se_revierte(self):
        """Bloqueo del consejo: una vista más lenta que SINCONEXION_RESERVA_MINUTOS perdía su reserva a manos de otro
        proceso y las dos hacían commit. Aquí la vista misma simula al otro: borra la reserva y deja la suya."""

        @idempotente
        def robada(request):
            Nota.objects.create(texto="doble")
            Envio.objects.filter(clave=CLAVE).delete()
            Envio.objects.create(clave=CLAVE, usuario=self.ana, ruta="/x/", huella="otra", estado=Envio.Estado.HECHO)
            return JsonResponse({"ok": True})

        respuesta = robada(self.peticion())
        self.assertEqual((respuesta.status_code, respuesta["X-DM-Envio"]), (503, "en-curso"))
        self.assertFalse(Nota.objects.exists())

    def test_la_huella_lleva_el_query_string_y_el_cuerpo_json(self):
        """Hallazgo de revisión: la huella ignoraba el query string y los cuerpos JSON: otra petición con la misma
        clave recibía la respuesta guardada de la primera."""
        from django.http import JsonResponse

        @idempotente
        def vista(request):
            return JsonResponse({"ok": True})

        self.assertEqual(vista(self.peticion("/x/?folio=1")).status_code, 200)
        self.assertEqual(vista(self.peticion("/x/?folio=1"))["X-DM-Envio"], "repetido")
        self.assertEqual(vista(self.peticion("/x/?folio=2")).status_code, 409)
        Envio.objects.all().delete()
        json_ = {"content_type": "application/json"}
        self.assertEqual(vista(self.peticion("/y/", '{"monto": 1}', **json_)).status_code, 200)
        self.assertEqual(vista(self.peticion("/y/", '{"monto": 1}', **json_))["X-DM-Envio"], "repetido")
        self.assertEqual(vista(self.peticion("/y/", '{"monto": 9}', **json_)).status_code, 409)

    def test_la_huella_de_un_formulario_sin_query_no_cambia(self):
        from djangom.sinconexion.idempotencia import huella

        peticion = RequestFactory().post("/sc/captura/", {"titulo": "Uno"})
        # El valor de 0.12.0: una clave guardada antes del arreglo sigue empatando.
        import hashlib

        esperado = hashlib.sha256(b"/sc/captura/" + b"\0ctitulo\0Uno").hexdigest()
        self.assertEqual(huella(peticion), esperado)

    def test_sinconexion_purgar_borra_lo_viejo_y_respeta_los_dias(self):
        """Hallazgo de revisión: purgar no tenía comando y el cuerpo guardado se quedaba para siempre."""
        from datetime import timedelta
        from io import StringIO

        from django.core.management import call_command
        from django.utils import timezone

        for clave, dias in (("a" * 8, 100), ("b" * 8, 40), ("c" * 8, 1)):
            envio = Envio.objects.create(clave=clave, usuario=self.ana, ruta="/x/", huella="h")
            Envio.objects.filter(pk=envio.pk).update(creado=timezone.now() - timedelta(days=dias))
        salida = StringIO()
        call_command("sinconexion_purgar", stdout=salida)  # 90 días por defecto
        self.assertIn("1 envíos purgados", salida.getvalue())
        call_command("sinconexion_purgar", "--dias", "30", stdout=StringIO())
        self.assertEqual(list(Envio.objects.values_list("clave", flat=True)), ["c" * 8])

    def test_mixin_de_vista_de_clase(self):
        from django.http import JsonResponse
        from django.views import View

        class Alta(Idempotente, View):
            veces = 0

            def post(self, request):
                Alta.veces += 1
                return JsonResponse({"ok": True})

        vista = Alta.as_view()
        for _ in range(2):
            peticion = RequestFactory().post("/x/", {"a": "1"}, headers={"X-DM-Clave": CLAVE})
            peticion.user = self.ana
            self.assertEqual(vista(peticion).status_code, 200)
        self.assertEqual(Alta.veces, 1)


@skipUnless(_admite_hilos("hilos"), "La base «hilos» tiene que ser Postgres o SQLite en archivo para correr hilos.")
@override_settings(DATABASE_ROUTERS=["tests.test_bandeja_hilos.TodoAHilos"], ROOT_URLCONF="tests.sinconexion_urls",
                   DJANGOM=AJUSTES)  # fmt: skip
class ConcurrenciaTests(TransactionTestCase):
    databases = {"hilos"}

    def test_la_misma_clave_a_la_vez_corre_la_vista_una_vez(self):
        ana = User.objects.create_user("ana", password="x")
        barrera = threading.Barrier(6)
        resultados, errores = [], []

        def correr():
            try:
                cliente = Client()
                cliente.force_login(ana)
                barrera.wait()
                resultados.append(cliente.post("/sc/captura/", {"titulo": "Uno"}, headers=cabeceras()).status_code)
            except Exception as error:  # noqa: BLE001 - la prueba reporta cualquier error del hilo
                errores.append(error)
            finally:
                connections.close_all()

        hilos = [threading.Thread(target=correr) for _ in range(6)]
        for hilo in hilos:
            hilo.start()
        for hilo in hilos:
            hilo.join(30)
        self.assertEqual(errores, [])
        self.assertEqual(len(resultados), 6)
        self.assertTrue(set(resultados) <= {200, 503}, resultados)
        self.assertIn(200, resultados)
        self.assertEqual(Nota.objects.count(), 1)
        self.assertEqual(Envio.objects.get().estado, Envio.Estado.HECHO)
        # El que esperó repite y recibe la respuesta guardada.
        cliente = Client()
        cliente.force_login(ana)
        self.assertEqual(cliente.post("/sc/captura/", {"titulo": "Uno"}, headers=cabeceras()).status_code, 200)
        self.assertEqual(Nota.objects.count(), 1)


@skipUnless(connections["hilos"].vendor == "postgresql", "SQLite tiene un solo escritor: el segundo proceso no avanza.")
@override_settings(DATABASE_ROUTERS=["tests.test_bandeja_hilos.TodoAHilos"], ROOT_URLCONF="tests.sinconexion_urls",
                   DJANGOM=AJUSTES)  # fmt: skip
class ReservaVencidaTests(TransactionTestCase):
    databases = {"hilos"}

    def test_una_vista_lenta_que_pierde_su_reserva_no_hace_commit(self):
        """Bloqueo del consejo: si la vista tarda más que SINCONEXION_RESERVA_MINUTOS, otro proceso retoma la reserva
        y los dos hacían commit (dos Notas). Ahora `_guardar` solo marca la reserva propia; la otra se revierte."""
        from tests import sinconexion_urls

        ana = User.objects.create_user("ana", password="x")
        entro, seguir = threading.Event(), threading.Event()
        sinconexion_urls.PAUSA.update(entro=entro, seguir=seguir)
        resultado, errores = {}, []

        def primera():
            try:
                cliente = Client()
                cliente.force_login(ana)
                resultado["a"] = cliente.post("/sc/lenta/", {"titulo": "Uno"}, headers=cabeceras())
            except Exception as error:  # noqa: BLE001 - la prueba reporta cualquier error del hilo
                errores.append(error)
            finally:
                connections.close_all()

        hilo = threading.Thread(target=primera)
        hilo.start()
        try:
            self.assertTrue(entro.wait(15))
            Envio.objects.filter(clave=CLAVE).update(actualizado=timezone.now() - timedelta(hours=1))
            cliente = Client()
            cliente.force_login(ana)
            segunda = cliente.post("/sc/lenta/", {"titulo": "Uno"}, headers=cabeceras())
            self.assertEqual((segunda.status_code, segunda["X-DM-Envio"]), (200, "hecho"))
        finally:
            seguir.set()
            hilo.join(30)
            sinconexion_urls.PAUSA.update(entro=None, seguir=None)
        self.assertEqual(errores, [])
        self.assertEqual((resultado["a"].status_code, resultado["a"]["X-DM-Envio"]), (503, "en-curso"))
        self.assertEqual(Nota.objects.count(), 1)
        self.assertEqual(Envio.objects.get().estado, Envio.Estado.HECHO)


@override_settings(ROOT_URLCONF="tests.sinconexion_urls", DJANGOM=AJUSTES)
class PwaTests(TestCase):
    def test_manifiesto_neutro_por_defecto(self):
        with self.settings(DJANGOM={}):
            datos = json.loads(Client().get("/sinconexion/manifiesto.webmanifest").content)
        self.assertEqual(datos["name"], "CRM")
        self.assertEqual((datos["start_url"], datos["scope"], datos["display"]), ("/", "/", "standalone"))
        self.assertEqual([i["sizes"] for i in datos["icons"]], ["192x192", "512x512", "512x512"])

    def test_manifiesto_desde_ajustes(self):
        ajustes = {**AJUSTES, "SINCONEXION_NOMBRE": "Campo", "SINCONEXION_COLOR_TEMA": "#112233",
                   "SINCONEXION_START_URL": "/inicio/", "SINCONEXION_ICONOS": [{"src": "x/i.png", "sizes": "48x48"}]}  # fmt: skip
        with self.settings(DJANGOM=ajustes):
            respuesta = Client().get("/sinconexion/manifiesto.webmanifest")
        self.assertEqual(respuesta["Content-Type"], "application/manifest+json")
        datos = json.loads(respuesta.content)
        self.assertEqual((datos["name"], datos["theme_color"], datos["start_url"]), ("Campo", "#112233", "/inicio/"))
        self.assertEqual(datos["icons"], [{"src": "/static/x/i.png", "sizes": "48x48"}])

    def test_service_worker_con_su_alcance_y_sin_cache(self):
        with self.settings(DJANGOM={**AJUSTES, "SINCONEXION_ALCANCE": "/crm/"}):
            respuesta = Client().get("/sinconexion/sw.js")
        self.assertEqual(respuesta.status_code, 200)
        self.assertTrue(respuesta["Content-Type"].startswith("text/javascript"))
        self.assertEqual(respuesta["Service-Worker-Allowed"], "/crm/")
        self.assertEqual(respuesta["Cache-Control"], "no-cache")
        cuerpo = respuesta.content.decode()
        self.assertIn('"cascaron": "dm-sc-cascaron-1-v1"', cuerpo)
        self.assertIn("/static/djangom/ui/nucleo.js", cuerpo)
        self.assertIn("/sinconexion/sin-senal/", cuerpo)
        self.assertIn('"push": ""', cuerpo)

    def test_service_worker_con_push_de_bandeja(self):
        with self.settings(DJANGOM={**AJUSTES, "SINCONEXION_PUSH": True}):
            cuerpo = Client().get("/sinconexion/sw.js").content.decode()
        self.assertIn('"push": "/static/djangom/bandeja/sw.js"', cuerpo)

    def test_version_cambia_con_el_cascaron(self):
        from djangom.sinconexion import ajustes

        with self.settings(DJANGOM={}):
            una = ajustes.version()
        with self.settings(DJANGOM={"SINCONEXION_CASCARON_EXTRA": ["/extra.css"]}):
            otra = ajustes.version()
        self.assertNotEqual(una, otra)

    def test_el_service_worker_recorre_los_estaticos_una_vez(self):
        """Hallazgo de revisión: configuracion_sw() recorría cascaron() tres veces por petición."""
        from unittest import mock

        from djangom.sinconexion import ajustes

        ajustes._olvidar_cascarones()
        with mock.patch.object(ajustes.finders, "get_finders", wraps=ajustes.finders.get_finders) as recorrido:
            Client().get("/sinconexion/sw.js")
            Client().get("/sinconexion/sw.js")
        self.assertEqual(recorrido.call_count, 1)
        with self.settings(DJANGOM={**AJUSTES, "SINCONEXION_CASCARON_EXTRA": ["/extra.css"]}):
            self.assertIn("/extra.css", ajustes.cascaron())  # otros ajustes, otro cascarón

    def test_push_o_static_url_de_otro_origen_lo_rechaza_el_check(self):
        """Hallazgo de revisión: SINCONEXION_PUSH o STATIC_URL absolutos de otro origen acababan en importScripts."""
        from djangom.sinconexion.checks import revisar_importaciones

        self.assertEqual(revisar_importaciones(), [])
        with self.settings(DJANGOM={**AJUSTES, "SINCONEXION_PUSH": "https://otro.sitio/push.js"}):
            self.assertEqual([e.id for e in revisar_importaciones()], ["djangom_sinconexion.E001"])
        with self.settings(STATIC_URL="https://cdn.otro.sitio/static/"):
            self.assertEqual([e.id for e in revisar_importaciones()], ["djangom_sinconexion.E002"])
        with self.settings(DJANGOM={**AJUSTES, "SINCONEXION_PUSH": "/push/sw.js"}):
            self.assertEqual(revisar_importaciones(), [])

    def test_paginas_del_dia_solo_del_sitio_y_con_pendientes(self):
        ana = User.objects.create_user("ana", password="x")
        cliente = Client()
        cliente.force_login(ana)
        respuesta = cliente.get("/sinconexion/dia/", headers={"Accept": "application/json"})
        self.assertEqual(respuesta["Cache-Control"], "no-store")
        self.assertEqual(
            json.loads(respuesta.content)["urls"], ["/sc/ficha/1/", "/sc/ficha/2/", "/sinconexion/pendientes/"]
        )
        self.assertEqual(Client().get("/sinconexion/dia/", headers={"Accept": "application/json"}).status_code, 401)

    def test_sin_senal_y_pendientes(self):
        self.assertContains(Client().get("/sinconexion/sin-senal/"), "data-dm-sc-pendientes")
        ana = User.objects.create_user("ana", password="x")
        cliente = Client()
        cliente.force_login(ana)
        self.assertContains(cliente.get("/sinconexion/pendientes/"), "dm-sinconexion-config")

    def test_cabecera(self):
        html = Template("{% load djangom_sinconexion %}{% sinconexion_cabecera %}").render(Context({}))
        self.assertIn('<link rel="manifest" href="/sinconexion/manifiesto.webmanifest">', html)
        self.assertIn('name="apple-mobile-web-app-capable"', html)
        self.assertIn('rel="apple-touch-icon"', html)
        self.assertIn("djangom/sinconexion/sinconexion.js", html)
        self.assertIn('"sw": "/sinconexion/sw.js"', html)
