"""djangom.web: responder a fetch/htmx/formulario, middleware de sesión, páginas de error, salud y seguridad.

Las pruebas portadas conservan el hallazgo que las originó: cimejal (D1, D2, D33, R19, R20, r=15, n=45, M17) y Creativo
(H07, H36, H37, H135, N36, F03). Las de la unión (la misma vista para los tres clientes, open redirect, ids
enormes, rutas sin sesión configurables) son nuevas.
"""

import json
from datetime import timedelta
from unittest import mock

from django import forms
from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import DatabaseError
from django.template import loader
from django.test import Client, RequestFactory, SimpleTestCase, TestCase, override_settings
from django.urls import reverse, set_script_prefix
from django.views import defaults

from djangom.web.contrasena_temporal import (
    SESION_CONTRASENA_TEMPORAL,
    confirmar_marca,
    marcar_contrasena_temporal,
    tiene_contrasena_temporal,
)
from djangom.web.middleware import SoloPostAPantallaMiddleware, ruta_sin_sesion
from djangom.web.models import ContrasenaTemporal
from djangom.web.seguridad import ContrasenaParecidaALaCuenta, ip_cliente
from djangom.web.vistas import destino_seguro, errores_de, id_entero, pagina_de_origen, paginar

User = get_user_model()
AJAX = {"HTTP_X_REQUESTED_WITH": "XMLHttpRequest", "HTTP_ACCEPT": "application/json"}
HTMX = {"HTTP_HX_REQUEST": "true"}
# Lo que manda un dominio ajeno disfrazado de ruta local (cimejal R20).
MALOS = (
    "http://testserver//evil.example/robar",
    "http://testserver/\\evil.example/robar",
    "http://testserver///evil.example/x",
    "https://evil.example/x",
)
NEXT_MALOS = ("//evil.example/x", "/\\evil.example/x", "https://evil.example/x", "javascript:alert(1)")

MIDDLEWARE = [
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "djangom.web.middleware.SinCacheMiddleware",
    "djangom.web.middleware.QuienRespondeMiddleware",
    "djangom.web.middleware.SoloPostAPantallaMiddleware",
    "djangom.web.middleware.SesionRequeridaMiddleware",
    "djangom.web.middleware.CambioDeContrasenaMiddleware",
]
PLANTILLAS = {
    "pruebas/dialogo.html": (
        '<form class="dialogo">{% for campo in form %}<input name="{{ campo.html_name }}" value="{{ campo.value|default:"" }}">'
        '{% for e in campo.errors %}<p class="error" data-campo="{{ campo.html_name }}">{{ e }}</p>{% endfor %}{% endfor %}'
        '{% for e in form.non_field_errors %}<p class="error">{{ e }}</p>{% endfor %}</form>'
    ),
}
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "OPTIONS": {
            "loaders": [
                ("django.template.loaders.locmem.Loader", PLANTILLAS),
                "django.template.loaders.app_directories.Loader",
            ],
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    }
]

web = override_settings(
    ROOT_URLCONF="tests.web_urls",
    MIDDLEWARE=MIDDLEWARE,
    TEMPLATES=TEMPLATES,
    LOGIN_URL="login",
    LOGIN_REDIRECT_URL="inicio",
    CSRF_FAILURE_VIEW="djangom.web.vistas.csrf_fallo",
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
    STATIC_URL="/static/",
)


class Base(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.ana = User.objects.create_user("ana", password="clave-segura-123", first_name="Ana")
        cls.admin = User.objects.create_user("jefa", password="x", is_staff=True)


# --- La unión: una vista, tres clientes -------------------------------------------------------------


@web
class ResponderUnionTests(Base):
    """La misma vista de formulario responde a fetch (JSON, cimejal), a htmx (Creativo) y a un POST normal."""

    def setUp(self):
        self.client.force_login(self.ana)

    def test_exito_a_fetch_es_json_200(self):
        r = self.client.post(reverse("registro_nuevo"), {"nombre": "Uno"}, **AJAX)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json(), {"ok": True, "mensaje": "Registro Uno guardado.", "id": 7})

    def test_exito_a_htmx_es_204_con_hx_redirect_y_aviso(self):
        r = self.client.post(reverse("registro_nuevo") + "?next=/registros/7/", {"nombre": "Uno"}, **HTMX)
        self.assertEqual(r.status_code, 204)
        self.assertEqual(r["HX-Redirect"], "/registros/7/")
        self.assertContains(self.client.get("/registros/7/"), "Registro Uno guardado.")

    def test_exito_a_formulario_normal_redirige_con_aviso(self):
        r = self.client.post(reverse("registro_nuevo"), {"nombre": "Uno"})
        self.assertRedirects(r, reverse("registros"), fetch_redirect_response=False)
        self.assertContains(self.client.get(reverse("registros")), "Registro Uno guardado.")

    def test_error_a_fetch_es_json_400_con_errores_por_campo(self):
        """cimejal D2: un error de validación en un diálogo lo cerraba y dejaba el error en un aviso que se iba solo."""
        r = self.client.post(reverse("registro_nuevo"), {"nombre": "", "cantidad": "x"}, **AJAX)
        self.assertEqual(r.status_code, 400)
        datos = r.json()
        self.assertFalse(datos["ok"])
        self.assertEqual(datos["error"], "Nombre: Este campo es obligatorio.")
        self.assertEqual(set(datos["errores"]), {"nombre", "cantidad"})

    def test_error_a_htmx_con_plantilla_repinta_el_dialogo(self):
        r = self.client.post(reverse("registro_nuevo"), {"nombre": "", "cantidad": "3"}, **HTMX)
        self.assertEqual(r.status_code, 200)  # htmx no pinta un 4xx sin configurarlo
        self.assertContains(r, '<p class="error" data-campo="nombre">')
        self.assertContains(r, 'name="cantidad" value="3"')  # lo escrito no se pierde

    def test_error_a_htmx_sin_plantilla_es_el_mismo_json(self):
        r = self.client.post(reverse("registro_rapido"), {"nombre": ""}, **HTMX)
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()["errores"], {"nombre": ["Este campo es obligatorio."]})

    def test_error_a_formulario_normal_con_plantilla_es_422_con_lo_escrito(self):
        r = self.client.post(reverse("registro_nuevo"), {"nombre": "repetido", "cantidad": "4"})
        self.assertEqual(r.status_code, 422)
        self.assertContains(r, "Ya existe un registro con ese nombre.", status_code=422)
        self.assertContains(r, 'name="cantidad" value="4"', status_code=422)

    def test_error_a_formulario_normal_sin_plantilla_redirige_con_aviso(self):
        r = self.client.post(reverse("registro_rapido"), {"nombre": "", "next": "/registros/3/"})
        self.assertRedirects(r, "/registros/3/", fetch_redirect_response=False)
        self.assertContains(self.client.get("/registros/3/"), "Nombre: Este campo es obligatorio.")

    def test_errores_de_reglas_del_form_llegan_con_el_prefijo(self):
        """cimejal D2: los errores de clean() van en __all__ y los de campo con el nombre del control (prefijo)."""
        r = self.client.post(reverse("registro_rapido") + "?prefijo=p", {"p-nombre": "repetido"}, **AJAX)
        self.assertEqual(r.json()["errores"], {"__all__": ["Ya existe un registro con ese nombre."]})
        r = self.client.post(reverse("registro_rapido") + "?prefijo=p", {"p-cantidad": "x"}, **AJAX)
        self.assertEqual(set(r.json()["errores"]), {"p-nombre", "p-cantidad"})

    def test_exito_del_dialogo_deja_el_aviso_para_la_pagina_recargada(self):
        """cimejal D2: app.js recarga la página tras el 200: el aviso viaja como mensaje de Django."""
        r = self.client.post(reverse("registro_nuevo"), {"nombre": "Uno"}, HTTP_X_CRM_RECARGAR="1", **AJAX)
        self.assertNotIn("errores", r.json())
        self.assertContains(self.client.get(reverse("inicio")), "Registro Uno guardado.")

    def test_fetch_sin_recarga_no_deja_avisos_pendientes(self):
        """cimejal D2: el tablero muestra su propio aviso; no debe quedar otro para la página siguiente."""
        self.client.post(reverse("registro_nuevo"), {"nombre": "Uno"}, **AJAX)
        self.assertNotContains(self.client.get(reverse("inicio")), 'class="aviso"')

    def test_un_next_a_otro_sitio_no_se_sigue_en_ningun_cliente(self):
        for malo in NEXT_MALOS:
            with self.subTest(next=malo):
                r = self.client.post(reverse("registro_nuevo"), {"nombre": "Uno", "next": malo})
                self.assertRedirects(r, reverse("registros"), fetch_redirect_response=False)
                r = self.client.post(reverse("registro_nuevo"), {"nombre": "Uno", "next": malo}, **HTMX)
                self.assertEqual(r["HX-Redirect"], reverse("registros"))


class ResponderTests(SimpleTestCase):
    """Contrato de errores_de(): el texto del primer error, y los errores por campo para el JSON (cimejal)."""

    def test_errores_de_conserva_el_texto_y_lleva_los_campos(self):
        class F(forms.Form):
            nombre = forms.CharField(label="Nombre")

            def clean(self):
                raise forms.ValidationError("General")

        form = F(data={}, prefix="p")
        self.assertFalse(form.is_valid())
        mensaje = errores_de(form)
        self.assertEqual(str(mensaje), "Nombre: Este campo es obligatorio.")
        self.assertEqual(mensaje.errores, {"p-nombre": ["Este campo es obligatorio."], "__all__": ["General"]})
        self.assertEqual(json.loads(json.dumps({"e": mensaje}))["e"], "Nombre: Este campo es obligatorio.")

    def test_error_sin_form_no_trae_errores_por_campo(self):
        from djangom.web.vistas import responder

        peticion = RequestFactory().post("/x/", **AJAX)
        r = responder(peticion, "/", "Ese registro ya estaba cerrado.", ok=False)
        self.assertEqual(r.status_code, 400)
        self.assertEqual(json.loads(r.content), {"ok": False, "error": "Ese registro ya estaba cerrado."})


class DestinoSeguroTests(SimpleTestCase):
    """Open redirect: `next` y las cabeceras de origen solo valen si son del mismo sitio."""

    def peticion(self, next_=None, **cabeceras):
        datos = {"next": next_} if next_ is not None else {}
        return RequestFactory().get("/x/", datos, **cabeceras)

    def test_rechaza_destinos_de_otro_sitio(self):
        for malo in (
            "//evil.example/x",
            "/\\evil.example/x",
            "\\\\evil.example",
            "https://evil.example/",
            "javascript:alert(1)",
            "http:///evil.example",
            " //evil.example",
            "///evil.example",
        ):
            with self.subTest(next=malo):
                self.assertEqual(destino_seguro(self.peticion(malo), "/defecto/"), "/defecto/")

    def test_acepta_rutas_locales_y_aplica_el_ancla(self):
        self.assertEqual(destino_seguro(self.peticion("/a/?q=1#viejo"), "/d/"), "/a/?q=1#viejo")
        self.assertEqual(destino_seguro(self.peticion("/a/?q=1#viejo"), "/d/", ancla="lista"), "/a/?q=1#lista")
        self.assertEqual(destino_seguro(self.peticion(), "/d/", ancla="x"), "/d/#x")
        self.assertEqual(destino_seguro(self.peticion("http://testserver/a/"), "/d/"), "http://testserver/a/")

    def test_pagina_de_origen_solo_del_mismo_sitio(self):
        self.assertEqual(pagina_de_origen(self.peticion(HTTP_HX_CURRENT_URL="http://testserver/r/?a=1")), "/r/?a=1")
        self.assertEqual(pagina_de_origen(self.peticion(HTTP_REFERER="http://testserver/r/")), "/r/")
        for malo in MALOS:
            with self.subTest(referer=malo):
                self.assertEqual(pagina_de_origen(RequestFactory().post("/x/", HTTP_REFERER=malo)), "")
        # Sin cabecera confiable, un GET vuelve a sí mismo; un POST no se repite.
        self.assertEqual(pagina_de_origen(self.peticion(HTTP_REFERER="https://evil.example/")), "/x/")
        self.assertEqual(pagina_de_origen(RequestFactory().post("/x/")), "")


class IdEnteroTests(SimpleTestCase):
    def test_id_entero_solo_acepta_digitos_ascii(self):
        """Creativo H135: str.isdigit() acepta «²» y «①» y luego int() truena (500)."""
        self.assertEqual(id_entero("1996"), 1996)
        self.assertEqual(id_entero(" 12 "), 12)
        for malo in ("²", "①", "١٢", "1²", "1.5", "1e3", "-1", "+1", "abc", "", " ", None, 12, "9" * 25):
            with self.subTest(valor=malo):
                self.assertIsNone(id_entero(malo))

    def test_numeros_enormes_no_desbordan_el_bigint(self):
        self.assertEqual(id_entero("9" * 18), int("9" * 18))
        self.assertLess(id_entero("9" * 18), 2**63)
        self.assertIsNone(id_entero("9" * 19))
        self.assertIsNone(id_entero("1" + "0" * 400))


class PaginarTests(SimpleTestCase):
    def test_pagina_fuera_de_rango_o_que_no_es_numero(self):
        filas = list(range(120))
        self.assertEqual(paginar(RequestFactory().get("/", {"pagina": "2"}), filas).number, 2)
        self.assertEqual(paginar(RequestFactory().get("/", {"pagina": "99"}), filas).number, 3)
        self.assertEqual(paginar(RequestFactory().get("/", {"pagina": "²"}), filas).number, 1)


# --- Sesión vencida ---------------------------------------------------------------------------------


@web
class SesionVencidaTests(Base):
    """cimejal D1 (fetch), Creativo H37 (htmx) y N36 (formulario normal), en una sola SesionRequeridaMiddleware."""

    def test_fetch_sin_sesion_recibe_401_json_y_no_guarda(self):
        """cimejal D1: con la sesión vencida, un fetch recibía el 302 al login, lo seguía (200, HTML) y el tablero
        lo tomaba como éxito sin haber guardado nada."""
        r = self.client.post(
            reverse("registro_nuevo"),
            {"nombre": "Uno"},
            HTTP_REFERER="http://testserver/registros/?vista=lista",
            **AJAX,
        )
        self.assertEqual(r.status_code, 401)
        self.assertEqual(r["Content-Type"], "application/json")
        self.assertEqual(r["X-CRM-Sesion"], "vencida")
        datos = r.json()
        self.assertFalse(datos["ok"])
        self.assertIn("sesión", datos["error"])
        # Vuelve a la página desde la que se hizo el fetch, no a la URL del POST (que no se abre con GET).
        self.assertEqual(datos["login"], "/entrar/?next=/registros/%3Fvista%3Dlista")

    def test_fetch_sin_referer_o_de_otro_sitio_manda_al_login_sin_next(self):
        """cimejal D1 y R20."""
        r = self.client.post(reverse("registro_nuevo"), {"nombre": "Uno"}, **AJAX)
        self.assertEqual(r.json()["login"], "/entrar/")
        for referer in MALOS:
            with self.subTest(referer=referer):
                r = self.client.post(reverse("registro_nuevo"), {"nombre": "Uno"}, HTTP_REFERER=referer, **AJAX)
                self.assertEqual(r.status_code, 401)
                self.assertEqual(r.json()["login"], "/entrar/")

    def test_con_sesion_el_fetch_funciona_igual(self):
        self.client.force_login(self.ana)
        r = self.client.post(reverse("registro_nuevo"), {"nombre": "Uno"}, **AJAX)
        self.assertEqual(r.status_code, 200)

    def test_sin_sesion_va_al_login(self):
        """Creativo y cimejal: la navegación normal conserva la redirección de Django."""
        r = self.client.get(reverse("registros"))
        self.assertRedirects(r, "/entrar/?next=/registros/", fetch_redirect_response=False)

    def test_htmx_sin_sesion_redirige_la_pagina_completa(self):
        """Creativo H37: con el 302, htmx pintaba el login dentro del fragmento."""
        r = self.client.get(reverse("registros"), **HTMX)
        self.assertEqual(r.status_code, 204)
        self.assertEqual(r["HX-Redirect"], "/entrar/?next=/registros/")
        self.assertEqual(r["X-CRM-Sesion"], "vencida")

    def test_sesion_vencida_en_htmx_vuelve_a_la_pantalla_y_avisa(self):
        """Creativo H37: next es la pantalla (HX-Current-URL), no el endpoint del fragmento."""
        r = self.client.post(
            reverse("registro_nuevo"), {"nombre": "Uno"}, HTTP_HX_CURRENT_URL="http://testserver/registros/3/", **HTMX
        )
        self.assertEqual(r.status_code, 204)
        self.assertEqual(r["HX-Redirect"], "/entrar/?next=/registros/3/")
        self.assertContains(self.client.get(r["HX-Redirect"]), "Tu sesión terminó")

    def test_sesion_vencida_no_acepta_otro_sitio_como_destino(self):
        """Creativo H37: una HX-Current-URL ajena se ignora; un GET vuelve a sí mismo."""
        r = self.client.get(reverse("registros"), {"q": "x"}, HTTP_HX_CURRENT_URL="https://otro.ejemplo/robar/", **HTMX)
        self.assertEqual(r["HX-Redirect"], "/entrar/?next=/registros/%3Fq%3Dx")

    def test_post_sin_sesion_vuelve_a_la_pantalla_y_dice_que_no_se_guardo(self):
        """Creativo N36: un formulario normal enviado con la sesión vencida llevaba a next=<URL del POST>; al entrar,
        GET a esa URL daba 405 en blanco. Ahora vuelve a la pantalla de origen (Referer del mismo sitio) y lo avisa."""
        r = self.client.post(reverse("registro_borrar", args=[3]), HTTP_REFERER="http://testserver/registros/3/")
        self.assertEqual(r["Location"], "/entrar/?next=/registros/3/")
        self.assertContains(self.client.get(r["Location"]), "no se guardó")
        # Sin Referer, o de otro sitio, no se repite el POST: el login sin next (después, LOGIN_REDIRECT_URL).
        r = self.client.post(reverse("registro_borrar", args=[3]), HTTP_REFERER="https://otro.ejemplo/x/")
        self.assertEqual(r["Location"], "/entrar/")


@web
class RutasSinSesionTests(Base):
    """Lo que pasa sin sesión: @login_not_required, las vistas con nombre en WEB_VISTAS_SIN_SESION y los prefijos."""

    def test_vista_con_login_not_required(self):
        self.assertEqual(self.client.get(reverse("abierta")).status_code, 200)

    def test_vista_por_nombre_configurable(self):
        self.assertEqual(self.client.get(reverse("publica")).status_code, 302)
        with self.settings(DJANGOM={"WEB_VISTAS_SIN_SESION": ("publica",)}):
            self.assertEqual(self.client.get(reverse("publica")).status_code, 200)

    def test_prefijo_configurable_y_estaticos_por_defecto(self):
        self.assertTrue(ruta_sin_sesion(RequestFactory().get("/static/app.css")))
        self.assertFalse(ruta_sin_sesion(RequestFactory().get("/media/contrato.pdf")))
        self.assertEqual(self.client.get("/registros/").status_code, 302)
        with self.settings(DJANGOM={"WEB_PREFIJOS_SIN_SESION": ("/registros/",)}):
            self.assertEqual(self.client.get("/registros/").status_code, 200)
        with self.settings(DJANGOM={"WEB_PREFIJOS_SIN_SESION": ()}):
            self.assertFalse(ruta_sin_sesion(RequestFactory().get("/static/app.css")))


# --- Páginas de error, CSRF, entrar y salir ---------------------------------------------------------


@web
class PaginasDeErrorTests(Base):
    """cimejal D33 y Creativo H07: 403, 404, 500, 400 y CSRF salían en inglés, con el diseño de Django y sin salida."""

    def test_404_en_espanol_en_la_caja(self):
        # Una ruta que no existe no llega a process_view: también sin sesión es 404, y en la caja.
        r = self.client.get("/no-existe-esta-ruta/")
        self.assertContains(r, '<html lang="es">', status_code=404)
        self.assertContains(r, "No encontramos esa página", status_code=404)
        self.assertContains(r, 'class="dm-caja"', status_code=404)
        self.assertContains(r, 'href="/"', status_code=404)
        self.assertNotContains(r, "Not Found", status_code=404)

    def test_403_en_espanol(self):
        self.client.force_login(self.ana)
        r = self.client.get(reverse("prohibida"))
        self.assertContains(r, "No tienes permiso", status_code=403)
        self.assertNotContains(r, "Forbidden", status_code=403)

    def test_500_autonomo_en_espanol(self):
        """cimejal D33: el 500 se pinta sin contexto ni base de datos: no puede depender de una base.html."""
        html = loader.get_template("500.html").render()
        self.assertIn('<html lang="es">', html)
        self.assertIn("Algo falló de nuestro lado", html)
        self.assertIn('href="/"', html)
        r = defaults.server_error(RequestFactory().get("/"))
        self.assertEqual(r.status_code, 500)
        self.assertIn("Algo falló de nuestro lado", r.content.decode())

    def test_400_en_espanol(self):
        """Creativo H07: «Bad Request (400)» en inglés."""
        r = defaults.bad_request(RequestFactory().get("/"), Exception())
        html = r.content.decode()
        self.assertIn('lang="es"', html)
        self.assertIn("No pudimos abrir esa dirección", html)
        self.assertNotIn("Bad Request", html)

    def test_plantillas_sin_marca(self):
        for nombre in ("400.html", "403.html", "404.html", "500.html", "403_csrf.html", "registration/caja.html"):
            with self.subTest(plantilla=nombre):
                fuente = loader.get_template(nombre).template.source
                self.assertNotIn("crm/", fuente)
                self.assertNotIn("<img", fuente)


@web
class CsrfTests(Base):
    """cimejal D33/R20 y Creativo H07: token vencido en español, JSON para fetch y htmx, y un «volver» seguro."""

    def setUp(self):
        self.cliente = Client(enforce_csrf_checks=True)
        self.cliente.force_login(self.ana)

    def test_formulario_normal_pide_recargar_y_no_dice_permiso(self):
        r = self.cliente.post(
            reverse("registro_nuevo"), {"nombre": "x"}, HTTP_REFERER="http://testserver/registros/?q=a"
        )
        self.assertEqual(r.status_code, 403)
        self.assertEqual(r["X-CRM-Error"], "csrf")
        self.assertContains(r, "Página vencida", status_code=403)
        self.assertContains(r, 'href="/registros/?q=a"', status_code=403)
        self.assertNotContains(r, "Forbidden", status_code=403)

    def test_fetch_y_htmx_reciben_json(self):
        for cabeceras in (AJAX, HTMX):
            with self.subTest(cabeceras=cabeceras):
                r = self.cliente.post(reverse("registro_nuevo"), {"nombre": "x"}, **cabeceras)
                self.assertEqual(r.status_code, 403)
                self.assertEqual(r["X-CRM-Error"], "csrf")
                self.assertTrue(r.json()["recargar"])
                self.assertIn("Recárgala", r.json()["error"])

    def test_403_csrf_no_enlaza_a_otro_dominio(self):
        """cimejal R20: «Volver a la página» con la ruta del Referer sin validar llevaba a otro dominio."""
        for referer in MALOS:
            with self.subTest(referer=referer):
                r = self.cliente.post(reverse("registro_nuevo"), {"nombre": "x"}, HTTP_REFERER=referer)
                self.assertEqual(r.status_code, 403)
                self.assertNotContains(r, "evil.example", status_code=403)
                self.assertContains(r, 'href="/"', status_code=403)

    def test_403_csrf_sin_sesion_no_lleva_a_otro_dominio(self):
        cliente = Client(enforce_csrf_checks=True)
        for referer in MALOS:
            with self.subTest(referer=referer):
                r = cliente.post(reverse("logout"), HTTP_REFERER=referer)
                self.assertEqual(r.status_code, 403)
                self.assertNotContains(r, "evil.example", status_code=403)


@web
class EntrarYSalirTests(Base):
    def test_htmx_no_guarda_paginas_en_localstorage(self):
        """Creativo H37: la caché de historial de htmx de la sesión anterior se borra al llegar al login."""
        self.assertContains(self.client.get(reverse("login")), 'localStorage.removeItem("htmx-history-cache")')

    @override_settings(AXES_FAILURE_LIMIT=5, AXES_COOLOFF_TIME=timedelta(minutes=15))
    def test_login_fallido_enfoca_la_contrasena_y_avisa_el_limite(self):
        """Creativo H38: tras un fallo el foco va a Contraseña y la pantalla avisa la pausa de axes."""
        r = self.client.post(reverse("login"), {"username": "ana", "password": "mala"})
        html = r.content.decode()
        self.assertRegex(html, r'id="id_password"[^>]*autofocus')
        self.assertNotRegex(html, r'id="id_username"[^>]*autofocus')
        self.assertIn('aria-describedby="error-login"', html)
        self.assertIn("Tras 5 intentos fallidos el acceso se pausa 15 minutos.", html)

    def test_login_sin_axes_no_promete_pausa(self):
        r = self.client.post(reverse("login"), {"username": "ana", "password": "mala"})
        self.assertContains(r, "no coinciden")
        self.assertNotContains(r, "se pausa")

    def test_entrar_y_volver_a_next(self):
        r = self.client.post(
            reverse("login"), {"username": "ana", "password": "clave-segura-123", "next": "/registros/"}
        )
        self.assertRedirects(r, "/registros/", fetch_redirect_response=False)

    def test_get_a_salir_pregunta_y_no_cierra_la_sesion(self):
        """Creativo H07: un GET a /salir/ daba un 405 en blanco."""
        self.client.force_login(self.ana)
        r = self.client.get(reverse("logout"))
        self.assertContains(r, "¿Cierras tu sesión")
        self.assertContains(r, 'method="post"')
        self.assertEqual(self.client.get(reverse("inicio")).status_code, 200)  # sigue dentro
        r = self.client.post(reverse("logout"))
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.client.get(reverse("inicio")).status_code, 302)

    def test_get_a_salir_sin_sesion_va_al_login_sin_volver_a_salir(self):
        """Creativo H07: con next=/salir/, al entrar caía en «¿Cierras tu sesión?» justo después de iniciar sesión."""
        r = self.client.get(reverse("logout"))
        self.assertRedirects(r, reverse("login"), fetch_redirect_response=False)

    def test_quien_no_es_staff_vuelve_al_inicio_en_vez_del_login_del_admin(self):
        """Creativo: el login del admin invitaba a «autenticarse con otra cuenta»."""
        self.client.force_login(self.ana)
        r = self.client.get("/admin/login/?next=/admin/", follow=True)
        self.assertRedirects(r, reverse("inicio"))
        self.assertContains(r, "solo la abre el administrador")

    def test_admin_sin_sesion_usa_el_login_propio_y_staff_pasa(self):
        r = self.client.get("/admin/login/?next=/admin/")
        self.assertRedirects(r, "/entrar/?next=/admin/", fetch_redirect_response=False)
        self.client.force_login(self.admin)
        self.assertRedirects(
            self.client.get("/admin/login/?next=//evil.example/"), "/admin/", fetch_redirect_response=False
        )


# --- Respuestas: caché, quién responde, 405 ---------------------------------------------------------


@web
class RespuestasTests(Base):
    def test_paginas_con_sesion_no_se_guardan_en_cache(self):
        """Creativo H36: tras cerrar sesión en una PC compartida, «Atrás» mostraba páginas con datos."""
        self.client.force_login(self.ana)
        for url in (reverse("inicio"), reverse("registros"), reverse("registro", args=[3])):
            with self.subTest(url=url):
                self.assertIn("no-store", self.client.get(url)["Cache-Control"])
        self.assertIn("no-store", self.client.get(reverse("registros"), **HTMX)["Cache-Control"])
        self.client.logout()
        self.assertFalse(self.client.get(reverse("abierta")).has_header("Cache-Control"))

    def test_respuesta_de_htmx_y_fetch_dice_de_quien_es_la_sesion(self):
        """Creativo F03: app.js compara X-CRM-Usuario con el data-usuario de la página y recarga si no coinciden."""
        self.client.force_login(self.ana)
        self.assertEqual(self.client.get(reverse("registros"), **HTMX)["X-CRM-Usuario"], str(self.ana.pk))
        self.assertEqual(self.client.get(reverse("registros"), **AJAX)["X-CRM-Usuario"], str(self.ana.pk))
        self.assertNotIn("X-CRM-Usuario", self.client.get(reverse("inicio")))
        self.client.logout()
        self.assertNotIn("X-CRM-Usuario", self.client.get(reverse("abierta"), **HTMX))

    def test_url_de_solo_post_por_get_vuelve_a_su_pantalla(self):
        """Creativo H07, N36: recargar o un next viejo hacían GET a una URL que solo acepta POST: «HTTP ERROR 405»."""
        self.client.force_login(self.ana)
        r = self.client.get(reverse("registro_borrar", args=[3]))
        self.assertRedirects(r, reverse("registro", args=[3]), fetch_redirect_response=False)
        # htmx tiene su propio aviso de error: a él se le sigue respondiendo el 405.
        self.assertEqual(self.client.get(reverse("registro_borrar", args=[3]), **HTMX).status_code, 405)

    def test_pantalla_de_una_ruta(self):
        pantalla = SoloPostAPantallaMiddleware._pantalla_de
        self.assertEqual(pantalla("/registros/3/borrar/"), "/registros/3/")
        self.assertEqual(pantalla("/registros/nuevo/"), "/registros/")
        self.assertEqual(pantalla("/no/existe/"), "/")


# --- Salud ------------------------------------------------------------------------------------------


@web
class SaludTests(TestCase):
    """cimejal R19: el HEALTHCHECK pega a /salud/ (sin sesión ni base), la única ruta exenta de HTTPS."""

    def test_salud_sin_sesion_ni_base(self):
        with self.assertNumQueries(0):
            r = self.client.get(reverse("salud"))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.content, b"ok")
        self.assertTrue(r["Content-Type"].startswith("text/plain"))
        self.assertNotIn("Set-Cookie", r.headers)
        self.assertIn("no-cache", r["Cache-Control"])
        self.assertEqual(self.client.head(reverse("salud")).status_code, 200)
        self.assertEqual(self.client.post(reverse("salud")).status_code, 405)
        self.assertEqual(reverse("salud"), "/salud/")

    def test_salud_con_cookie_de_sesion_no_consulta_la_base(self):
        """cimejal n=45: con una cookie de sesión, CambioDeContrasenaMiddleware leía la sesión antes de ver que
        /salud/ no pide login; con la base caída, /salud/ respondía 500."""
        self.client.cookies[settings.SESSION_COOKIE_NAME] = "abc123xyz"
        with self.assertNumQueries(0):
            r = self.client.get(reverse("salud"))
        self.assertEqual((r.status_code, r.content), (200, b"ok"))

    @override_settings(SECURE_SSL_REDIRECT=True, SECURE_REDIRECT_EXEMPT=[r"^salud/$"])
    def test_salud_por_http_y_el_login_a_https(self):
        middleware = ["django.middleware.security.SecurityMiddleware", *MIDDLEWARE]
        with self.settings(MIDDLEWARE=middleware):
            self.assertEqual(self.client.get("/salud/").status_code, 200)
            r = self.client.get("/entrar/")
            self.assertEqual(r.status_code, 301)
            self.assertTrue(r["Location"].startswith("https://testserver/entrar/"))

    def test_salud_base_consulta_la_base(self):
        r = self.client.get(reverse("salud_base"))
        self.assertEqual((r.status_code, r.content), (200, b"ok"))
        with mock.patch("djangom.web.vistas.connection.cursor", side_effect=DatabaseError("caída")):
            r = self.client.get(reverse("salud_base"))
        self.assertEqual((r.status_code, r.content), (503, b"sin base"))


# --- Contraseña temporal ----------------------------------------------------------------------------


@web
class ContrasenaTemporalTests(Base):
    """cimejal M17: con una contraseña temporal asignada por otra persona, toda página lleva a cambiarla."""

    def entrar(self):
        c = Client()
        r = c.post(reverse("login"), {"username": "ana", "password": "clave-segura-123"})
        return c, r

    def test_las_cuentas_de_prueba_no_quedan_marcadas(self):
        """force_login y create_user no pasan por la marca: nada las desvía."""
        self.client.force_login(self.ana)
        self.assertEqual(self.client.get(reverse("inicio")).status_code, 200)
        self.assertFalse(ContrasenaTemporal.objects.exists())

    def test_entrar_con_contrasena_temporal_obliga_a_cambiarla(self):
        marcar_contrasena_temporal(self.ana, self.admin)
        c, r = self.entrar()
        self.assertRedirects(r, reverse("inicio"), target_status_code=302)
        self.assertTrue(c.session[SESION_CONTRASENA_TEMPORAL])
        self.assertRedirects(c.get(reverse("inicio")), reverse("cambiar_contrasena"), fetch_redirect_response=False)
        r = c.get(reverse("registros") + "?vista=lista")
        self.assertRedirects(r, "/cuenta/contrasena/?next=/registros/%3Fvista%3Dlista", fetch_redirect_response=False)
        self.assertEqual(c.get(reverse("cambiar_contrasena")).status_code, 200)
        # Sin desviar: salir, salud y lo que no pide sesión.
        self.assertEqual(c.get(reverse("salud")).status_code, 200)
        self.assertEqual(c.get(reverse("abierta")).status_code, 200)
        self.assertEqual(c.get(reverse("logout")).status_code, 200)

    def test_fetch_y_htmx_con_contrasena_temporal(self):
        marcar_contrasena_temporal(self.ana, self.admin)
        c, _ = self.entrar()
        r = c.post(reverse("registro_nuevo"), {"nombre": "Uno"}, HTTP_REFERER="http://testserver/registros/", **AJAX)
        self.assertEqual(r.status_code, 401)
        self.assertEqual(
            r.json(),
            {
                "ok": False,
                "error": "Cambia tu contraseña temporal para seguir.",
                "login": "/cuenta/contrasena/?next=/registros/",
            },
        )
        r = c.post(
            reverse("registro_nuevo"), {"nombre": "Uno"}, HTTP_HX_CURRENT_URL="http://testserver/registros/3/", **HTMX
        )
        self.assertEqual((r.status_code, r["HX-Redirect"]), (204, "/cuenta/contrasena/?next=/registros/3/"))

    def test_desde_una_pagina_permitida_no_manda_a_cambiarla(self):
        """coebsa (2026-11-26): la campanita del marco (hx-trigger="load") pedía una vista protegida desde la página de
        cambio y recibía HX-Redirect a esa misma página. Se recargaba sin fin, con el next anidado en cada vuelta
        (/cuenta/contrasena/?next=/cuenta/contrasena/%3Fnext%3D…), y no dejaba escribir; un fetch hacía lo mismo con el
        401 (sesionVencida navega a `login`). Quien ya está en una página permitida se queda ahí."""
        marcar_contrasena_temporal(self.ana, self.admin)
        c, _ = self.entrar()
        aviso = {"ok": False, "error": "Cambia tu contraseña temporal para seguir."}
        for origen in ("/cuenta/contrasena/?next=/registros/", reverse("logout")):
            with self.subTest(origen=origen):
                url = "http://testserver" + origen
                r = c.get(reverse("registros"), HTTP_HX_CURRENT_URL=url, **HTMX)
                self.assertEqual(r.status_code, 204)
                self.assertNotIn("HX-Redirect", r)
                self.assertNotIn("messages", r.cookies)  # ni un aviso apilado por vuelta
                r = c.post(reverse("registro_nuevo"), {"nombre": "Uno"}, HTTP_HX_CURRENT_URL=url, **HTMX)
                self.assertEqual((r.status_code, r.json(), r["X-CRM-Error"]), (403, aviso, "contrasena"))
                self.assertNotIn("HX-Redirect", r)
                r = c.get(reverse("registros"), HTTP_REFERER=url, **AJAX)
                self.assertEqual((r.status_code, r.json(), r["X-CRM-Error"]), (403, aviso, "contrasena"))
        # Desde una página que no lo está, sigue llevando a cambiarla; y la navegación normal, también.
        r = c.get(reverse("registros"), HTTP_HX_CURRENT_URL="http://testserver/registros/3/", **HTMX)
        self.assertEqual((r.status_code, r["HX-Redirect"]), (204, "/cuenta/contrasena/?next=/registros/3/"))
        r = c.get(reverse("registros"), HTTP_REFERER="http://testserver/cuenta/contrasena/")
        self.assertRedirects(r, "/cuenta/contrasena/?next=/registros/", fetch_redirect_response=False)

    def test_la_pagina_permitida_se_reconoce_con_el_sitio_bajo_un_prefijo(self):
        """HX-Current-URL trae la ruta completa (/crm/cuenta/contrasena/) y el URLconf no conoce el prefijo."""
        marcar_contrasena_temporal(self.ana, self.admin)
        c, _ = self.entrar()
        # Lo que hace WSGIHandler con SCRIPT_NAME; el cliente de pruebas no lo hace, y queda fijo para el hilo.
        set_script_prefix("/crm/")
        self.addCleanup(set_script_prefix, "/")
        r = c.get("/registros/", HTTP_HX_CURRENT_URL="http://testserver/crm/cuenta/contrasena/", **HTMX)
        self.assertEqual(r.status_code, 204)
        self.assertNotIn("HX-Redirect", r)

    def test_cambiarla_quita_la_marca(self):
        marcar_contrasena_temporal(self.ana, self.admin)
        c, _ = self.entrar()
        c.post(reverse("cambiar_contrasena"))
        self.assertFalse(tiene_contrasena_temporal(self.ana))
        self.assertEqual(c.get(reverse("inicio")).status_code, 200)

    def test_confirmar_marca_contra_la_base(self):
        marcar_contrasena_temporal(self.ana)
        c, _ = self.entrar()
        ContrasenaTemporal.objects.all().delete()  # la quitó quien administra
        peticion = RequestFactory().get("/")
        peticion.session = c.session
        peticion.user = self.ana
        self.assertFalse(confirmar_marca(peticion))
        self.assertNotIn(SESION_CONTRASENA_TEMPORAL, peticion.session)

    def test_la_url_de_cambio_es_configurable(self):
        marcar_contrasena_temporal(self.ana)
        c, _ = self.entrar()
        with self.settings(
            DJANGOM={"WEB_URL_CAMBIAR_CONTRASENA": "registros", "WEB_VISTAS_SIN_CAMBIO": ("registros",)}
        ):
            self.assertEqual(c.get(reverse("registros")).status_code, 200)
            self.assertRedirects(c.get(reverse("inicio")), reverse("registros"), fetch_redirect_response=False)


# --- Seguridad --------------------------------------------------------------------------------------


class IpClienteTests(SimpleTestCase):
    """ip_cliente para AXES_CLIENT_IP_CALLABLE: X-Forwarded-For solo detrás de proxies de confianza."""

    def peticion(self, xff="203.0.113.9, 198.51.100.7, 10.0.0.2"):
        return RequestFactory().get("/", REMOTE_ADDR="10.0.0.1", HTTP_X_FORWARDED_FOR=xff)

    def test_sin_proxy_no_se_cree_el_encabezado(self):
        with self.settings(DJANGOM={}):
            self.assertEqual(ip_cliente(self.peticion()), "10.0.0.1")

    def test_un_proxy_toma_la_ultima(self):
        with self.settings(DJANGOM={"WEB_PROXIES_DE_CONFIANZA": 1}):
            self.assertEqual(ip_cliente(self.peticion()), "10.0.0.2")

    def test_dos_proxies_y_lo_inventado_por_el_cliente_se_ignora(self):
        with self.settings(DJANGOM={"WEB_PROXIES_DE_CONFIANZA": 2}):
            self.assertEqual(ip_cliente(self.peticion()), "198.51.100.7")
            self.assertEqual(ip_cliente(self.peticion("198.51.100.7")), "198.51.100.7")
            self.assertEqual(ip_cliente(self.peticion("")), "10.0.0.1")

    def test_trust_x_forwarded_for_de_los_crm_de_origen(self):
        with self.settings(DJANGOM={}, TRUST_X_FORWARDED_FOR=True):
            self.assertEqual(ip_cliente(self.peticion()), "10.0.0.2")


class ContrasenaParecidaTests(TestCase):
    """cimejal r=15: el texto de UserAttributeSimilarityValidator en es-MX sale mal formado: «La contraseña es muy
    similar a  nombre de usuario.» (doble espacio, sin artículo) y «… a  Dirección de correo electrónico.»."""

    def assertMensaje(self, clave: str, dato: str):
        usuario = User(username="marialopez", first_name="María", last_name="López", email="maria@ejemplo.mx")
        with self.assertRaises(ValidationError) as error:
            ContrasenaParecidaALaCuenta().validate(clave, usuario)
        mensajes = error.exception.messages
        self.assertEqual(mensajes, [f"Se parece demasiado {dato} de la cuenta; elige otra."])
        self.assertEqual(error.exception.error_list[0].code, "password_too_similar")

    def test_cada_dato_con_su_articulo(self):
        self.assertMensaje("marialopez1", "al usuario")
        self.assertMensaje("maria@ejemplo.mx", "al correo")

    def test_una_contrasena_distinta_pasa(self):
        usuario = User(username="marialopez", first_name="María", email="maria@ejemplo.mx")
        ContrasenaParecidaALaCuenta().validate("Tornillo-Azul-48", usuario)
