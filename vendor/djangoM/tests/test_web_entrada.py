"""djangom.web: lo que entra por la petición (NUL, cuerpo chunked) y el cierre de la sesión (plazo absoluto, aviso).

Comparte rutas, middleware y usuarios con tests/test_web.py.
"""

from datetime import timedelta
from io import BytesIO

from django.contrib.messages import get_messages
from django.core.exceptions import RequestDataTooBig
from django.test import RequestFactory, SimpleTestCase, override_settings
from django.urls import reverse
from django.utils import timezone, translation
from django.views.decorators.csrf import csrf_exempt

from djangom.web import leer_cuerpo
from djangom.web.middleware import (
    MENSAJE_SESION_HTMX,
    MENSAJE_SESION_POST,
    SESION_INICIO,
    CaracterNulo,
    SinNulosMiddleware,
)

from .test_web import HTMX, MIDDLEWARE, Base, web

CON_NULOS = override_settings(MIDDLEWARE=["djangom.web.middleware.SinNulosMiddleware", *MIDDLEWARE])


@CON_NULOS
@web
class SinNulosTests(Base):
    """T1-02, cimejal 9c912b8: `?documentos=%00` llegaba al filtro y Postgres respondía 500."""

    def test_nul_en_la_consulta_responde_400(self):
        self.client.force_login(self.ana)
        self.assertEqual(self.client.get(reverse("registros"), {"q": "\x00"}).status_code, 400)
        self.assertEqual(self.client.get(reverse("registros") + "?%00=1").status_code, 400)
        self.assertEqual(self.client.get(reverse("registros"), {"q": "normal"}).status_code, 200)

    def test_nul_en_el_formulario_responde_400(self):
        self.client.force_login(self.ana)
        r = self.client.post(reverse("registro_nuevo"), {"nombre": "Uno\x00"})
        self.assertEqual(r.status_code, 400)


class SinNulosExentaTests(SimpleTestCase):
    def test_el_formulario_de_una_vista_csrf_exempt_no_se_lee(self):
        """Un webhook firma su cuerpo crudo: leer request.POST aquí lo consumiría."""
        middleware = SinNulosMiddleware(lambda r: None)
        peticion = RequestFactory().post("/webhook/", {"x": "\x00"})
        self.assertIsNone(middleware.process_view(peticion, csrf_exempt(lambda r: None), (), {}))
        self.assertFalse(hasattr(peticion, "_post"))
        with self.assertRaises(CaracterNulo):
            middleware.process_view(RequestFactory().post("/f/", {"x": "\x00"}), lambda r: None, (), {})


def _chunked(cuerpo: bytes, terminada: bool = True):
    """Lo que ve Django de un POST con Transfer-Encoding: chunked: sin Content-Length; gunicorn marca la entrada."""
    entorno = {"CONTENT_LENGTH": "", "wsgi.input": BytesIO(cuerpo)}
    if terminada:
        entorno["wsgi.input_terminated"] = True
    return RequestFactory().generic("POST", "/api/", b"", content_type="application/json", **entorno)


class LeerCuerpoTests(SimpleTestCase):
    """T1-03, cimejal e2a4e08: bajo gunicorn, un JSON mandado en chunked llegaba como cuerpo vacío."""

    def test_chunked_bajo_gunicorn_se_lee_entero(self):
        self.assertEqual(_chunked(b'{"a": 1}').body, b"")  # lo que veía la vista antes
        peticion = _chunked(b'{"a": 1}')
        self.assertEqual(leer_cuerpo(peticion), b'{"a": 1}')
        self.assertEqual(peticion.body, b'{"a": 1}')  # la firma del canal lo relee

    def test_sin_la_marca_no_se_lee_el_flujo(self):
        """runserver no termina el flujo: leerlo se quedaría esperando."""
        self.assertEqual(leer_cuerpo(_chunked(b"x", terminada=False)), b"")

    @override_settings(DATA_UPLOAD_MAX_MEMORY_SIZE=10)
    def test_tope(self):
        with self.assertRaises(RequestDataTooBig):
            leer_cuerpo(_chunked(b"x" * 11))
        self.assertEqual(leer_cuerpo(_chunked(b"x" * 10)), b"x" * 10)
        with self.assertRaises(RequestDataTooBig):
            leer_cuerpo(_chunked(b"x" * 6), maximo=5)
        # Con Content-Length, el tope del endpoint manda aunque pase de DATA_UPLOAD_MAX_MEMORY_SIZE (Meta manda 3 MB).
        peticion = RequestFactory().post("/api/", b"y" * 20, content_type="application/json")
        self.assertEqual(leer_cuerpo(peticion, maximo=20), b"y" * 20)
        with self.assertRaises(RequestDataTooBig):
            leer_cuerpo(RequestFactory().post("/api/", b"y" * 21, content_type="application/json"), maximo=20)

    def test_con_content_length_es_request_body(self):
        peticion = RequestFactory().post("/api/", b"hola", content_type="application/json")
        self.assertEqual(leer_cuerpo(peticion), b"hola")
        self.assertEqual(leer_cuerpo(peticion, maximo=100), b"hola")


class OpcionVaciaTests(SimpleTestCase):
    def test_opcion_vacia_del_select_en_espanol(self):
        """T1-19, coebsa 905ecf6: Django 6.1 pone «- Select an option -» y su catálogo «es» no lo traduce."""
        from django import forms
        from django.contrib.auth.models import Group

        campo = forms.ModelChoiceField(queryset=Group.objects.none())
        for idioma in ("es", "es-mx"):
            with self.subTest(idioma=idioma), translation.override(idioma):
                self.assertEqual(str(campo.empty_label), "Elige una opción")


CON_PLAZO = override_settings(
    MIDDLEWARE=[*MIDDLEWARE[:-2], "djangom.web.middleware.SesionAbsolutaMiddleware", *MIDDLEWARE[-2:]],
    DJANGOM={"WEB_SESION_ABSOLUTA_HORAS": 12},
)


@CON_PLAZO
@web
class SesionAbsolutaTests(Base):
    """T1-06, Creativo 13ad377 (req. 21): la sesión vence 12 h después de iniciada, usándola o no."""

    def entrar(self):
        r = self.client.post(reverse("login"), {"username": "ana", "password": "clave-segura-123"})
        self.assertEqual(r.status_code, 302)

    def test_el_login_fija_el_vencimiento_a_una_fecha(self):
        antes = timezone.now()
        self.entrar()
        vence = self.client.session.get_expiry_date()
        self.assertAlmostEqual((vence - antes).total_seconds(), 12 * 3600, delta=60)
        self.client.get(reverse("registros"))  # usarla no la corre hacia adelante
        self.assertEqual(self.client.session.get_expiry_date(), vence)

    def test_pasado_el_plazo_cierra_aunque_haya_actividad(self):
        self.entrar()
        self.assertEqual(self.client.get(reverse("registros")).status_code, 200)
        sesion = self.client.session
        sesion[SESION_INICIO] = (timezone.now() - timedelta(hours=13)).timestamp()
        sesion.set_expiry(None)  # como una cookie firmada o un vencimiento que otro código cambió
        sesion.save()
        r = self.client.get(reverse("registros"))
        self.assertRedirects(r, "/entrar/?next=/registros/", fetch_redirect_response=False)
        self.assertNotIn(SESION_INICIO, self.client.session)

    def test_dentro_del_plazo_sigue(self):
        self.entrar()
        sesion = self.client.session
        sesion[SESION_INICIO] = (timezone.now() - timedelta(hours=11)).timestamp()
        sesion.save()
        self.assertEqual(self.client.get(reverse("registros")).status_code, 200)

    @override_settings(DJANGOM={})
    def test_apagado_por_defecto(self):
        self.entrar()
        self.assertNotIn(SESION_INICIO, self.client.session)
        self.assertFalse(self.client.session.get("_session_expiry"))


FORMULARIOS = {"registro_nuevo": ("el registro nuevo", "captúralo"), "registro_borrar": "el borrado del registro"}


@override_settings(DJANGOM={"WEB_FORMULARIOS_SESION": FORMULARIOS})
@web
class AvisoDeFormularioPerdidoTests(Base):
    """T1-07, Creativo 7fc782f: «no se guardó lo último que hiciste» no decía qué había que volver a capturar."""

    def aviso(self, r):
        return [str(m) for m in get_messages(r.wsgi_request)]

    def test_post_normal_nombra_el_formulario(self):
        r = self.client.post(reverse("registro_nuevo"), {"nombre": "Uno"}, HTTP_REFERER="http://testserver/registros/")
        esperado = "Tu sesión terminó y no se guardó el registro nuevo. Vuelve a entrar y captúralo de nuevo."
        self.assertEqual(self.aviso(r), [esperado])

    def test_solo_la_frase(self):
        r = self.client.post(reverse("registro_borrar", args=[3]))
        esperado = "Tu sesión terminó y no se guardó el borrado del registro. Vuelve a entrar y repite el envío."
        self.assertEqual(self.aviso(r), [esperado])

    def test_htmx_post_tambien_y_get_sigue_igual(self):
        r = self.client.post(reverse("registro_nuevo"), {"nombre": "Uno"}, **HTMX)
        self.assertIn("el registro nuevo", self.aviso(r)[0])
        r = self.client.get(reverse("registros"), **HTMX)
        self.assertEqual(self.aviso(r)[-1], MENSAJE_SESION_HTMX)

    def test_lo_que_no_esta_usa_el_generico(self):
        r = self.client.post(reverse("registro_rapido"), {"nombre": "Uno"})
        self.assertEqual(self.aviso(r), [MENSAJE_SESION_POST])
