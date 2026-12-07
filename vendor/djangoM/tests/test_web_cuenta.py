"""«Mi cuenta» y «Cambiar mi contraseña» de djangom.web (T2-12, cimejal 23a5e1f y 3151533)."""

import threading
from unittest import skipUnless

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.db import connections
from django.test import TestCase, TransactionTestCase, override_settings

from djangom.web import cuenta
from djangom.web.contrasena_temporal import marcar_contrasena_temporal, tiene_contrasena_temporal
from tests.test_folios import _admite_hilos
from tests.test_web import TEMPLATES

User = get_user_model()
CLAVE = "clave-segura-123"

web = override_settings(
    ROOT_URLCONF="tests.web_cuenta_urls",
    TEMPLATES=TEMPLATES,
    LOGIN_URL="login",
    LOGIN_REDIRECT_URL="inicio",
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
    MIDDLEWARE=[
        "django.contrib.sessions.middleware.SessionMiddleware",
        "django.middleware.csrf.CsrfViewMiddleware",
        "django.contrib.auth.middleware.AuthenticationMiddleware",
        "django.contrib.messages.middleware.MessageMiddleware",
        "djangom.web.middleware.CambioDeContrasenaMiddleware",
    ],
)


def _datos(**cambios):
    return {"nombre": "Ana", "apellidos": "López", "correo": "ana@x.mx", "usuario": "ana", **cambios}


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.ana = User.objects.create_user("ana", email="ana@x.mx", password=CLAVE, first_name="Ana")
        self.beto = User.objects.create_user("beto", email="beto@x.mx", password=CLAVE, is_staff=True)


@web
class MiCuentaTests(Base):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.ana)

    def test_nombre_sin_contrasena(self):
        r = self.client.post("/cuenta/", _datos(nombre="Ana María"))
        self.assertRedirects(r, "/cuenta/", fetch_redirect_response=False)
        self.ana.refresh_from_db()
        self.assertEqual((self.ana.first_name, self.ana.last_name), ("Ana María", "López"))

    def test_pantalla_con_sus_datos(self):
        r = self.client.get("/cuenta/")
        self.assertContains(r, 'value="ana@x.mx"')
        self.assertContains(r, "Cambiar mi contraseña")

    def test_cambiar_usuario_o_correo_pide_la_contrasena(self):
        r = self.client.post("/cuenta/", _datos(usuario="anita"))
        self.assertEqual(r.status_code, 422)
        self.assertContains(r, cuenta.PIDE_CONTRASENA, status_code=422)
        r = self.client.post("/cuenta/", _datos(correo="otra@x.mx", contrasena_actual="mala"))
        self.assertContains(r, cuenta.CONTRASENA_INCORRECTA, status_code=422)
        self.ana.refresh_from_db()
        self.assertEqual((self.ana.username, self.ana.email), ("ana", "ana@x.mx"))

    def test_cambiar_usuario_con_contrasena_y_la_sesion_sigue(self):
        r = self.client.post("/cuenta/", _datos(usuario="anita", contrasena_actual=CLAVE), follow=True)
        self.assertContains(r, "entras con el usuario «anita»")
        self.ana.refresh_from_db()
        self.assertEqual(self.ana.username, "anita")
        self.assertEqual(self.client.get("/cuenta/").status_code, 200)

    def test_usuario_o_correo_de_otra_cuenta_sin_distinguir_mayusculas(self):
        r = self.client.post("/cuenta/", _datos(usuario="BETO", contrasena_actual=CLAVE))
        self.assertContains(r, "Ese usuario ya es de otra cuenta.", status_code=422)
        r = self.client.post("/cuenta/", _datos(correo="Beto@X.mx", contrasena_actual=CLAVE))
        self.assertContains(r, "Otra cuenta ya usa ese correo.", status_code=422)

    def test_correo_opcional_y_el_repetido_de_antes_pasa(self):
        User.objects.filter(pk=self.beto.pk).update(email="ana@x.mx")
        r = self.client.post("/cuenta/", _datos(nombre="Ana B."))
        self.assertEqual(r.status_code, 302, "el correo que ya tenía no la traba aunque otra lo repita")
        r = self.client.post("/cuenta/", _datos(correo="", contrasena_actual=CLAVE))
        self.assertEqual(r.status_code, 302)
        self.ana.refresh_from_db()
        self.assertEqual(self.ana.email, "")

    def test_rol_y_estado_del_post_se_ignoran(self):
        self.client.post("/cuenta/", {**_datos(), "is_staff": "on", "is_superuser": "on", "is_active": ""})
        self.ana.refresh_from_db()
        self.assertFalse(self.ana.is_staff or self.ana.is_superuser)
        self.assertTrue(self.ana.is_active)

    def test_sin_sesion_va_al_login(self):
        self.client.logout()
        r = self.client.get("/cuenta/")
        self.assertEqual(r.status_code, 302)
        self.assertIn("/entrar/", r["Location"])


@web
class CambiarContrasenaTests(Base):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.ana)

    def _post(self, actual=CLAVE, nueva="otra-clave-larga-9", confirmacion=None, **extra):
        datos = {"contrasena_actual": actual, "nueva": nueva, "confirmacion": confirmacion or nueva}
        return self.client.post("/cuenta/contrasena/", datos, **extra)

    def test_cambia_y_la_sesion_sigue(self):
        r = self._post()
        self.assertRedirects(r, "/", fetch_redirect_response=False)
        self.ana.refresh_from_db()
        self.assertTrue(self.ana.check_password("otra-clave-larga-9"))
        self.assertEqual(self.client.get("/cuenta/").status_code, 200)

    def test_pide_la_actual(self):
        r = self._post(actual="mala")
        self.assertContains(r, cuenta.CONTRASENA_INCORRECTA, status_code=422)
        self.ana.refresh_from_db()
        self.assertTrue(self.ana.check_password(CLAVE))

    def test_no_coinciden_o_es_la_misma(self):
        self.assertContains(self._post(confirmacion="diferente-9"), "no coinciden", status_code=422)
        self.assertContains(self._post(nueva=CLAVE), "distinta de la actual", status_code=422)

    @override_settings(DJANGOM={"WEB_CUENTA_INTENTOS": 3, "WEB_CUENTA_PAUSA_MINUTOS": 10})
    def test_limite_de_intentos_compartido_con_mi_cuenta(self):
        for _ in range(2):
            self._post(actual="mala")
        self.client.post("/cuenta/", _datos(usuario="anita", contrasena_actual="mala"))
        r = self._post()
        self.assertContains(r, "Demasiados intentos", status_code=422)
        self.ana.refresh_from_db()
        self.assertTrue(self.ana.check_password(CLAVE), "durante el bloqueo ni la correcta pasa")

    @override_settings(DJANGOM={"WEB_CUENTA_INTENTOS": 3, "WEB_CUENTA_PAUSA_MINUTOS": 10})
    def test_rafaga_en_paralelo_no_prueba_mas_de_n(self):
        """Revisión de seguridad 2b: con get y set, N POST a la vez leían 0 fallos y probaban N contraseñas. Aquí cada
        lectura ve 0, como en la ráfaga; el intento 4 queda bloqueado aunque traiga la buena."""
        from unittest import mock

        with mock.patch.object(cuenta.cache, "get", return_value=0):
            for _ in range(3):
                with self.assertRaisesMessage(ValidationError, cuenta.CONTRASENA_INCORRECTA):
                    cuenta.comprobar_contrasena_actual(self.ana, "mala")
            with self.assertRaisesMessage(ValidationError, "Demasiados intentos"):
                cuenta.comprobar_contrasena_actual(self.ana, CLAVE)

    def test_aviso_de_cache_por_proceso(self):
        from djangom.web.checks import revisar_mi_cuenta

        for backend, ids in (
            ("django.core.cache.backends.locmem.LocMemCache", ["djangom_web.W001"]),
            ("django.core.cache.backends.dummy.DummyCache", ["djangom_web.W001"]),
            ("django.core.cache.backends.db.DatabaseCache", []),
        ):
            with self.subTest(backend), override_settings(CACHES={"default": {"BACKEND": backend, "LOCATION": "t"}}):
                self.assertEqual([a.id for a in revisar_mi_cuenta()], ids)
        with override_settings(ROOT_URLCONF="tests.web_urls"):
            self.assertEqual(revisar_mi_cuenta(), [])

    def test_quita_la_contrasena_temporal(self):
        marcar_contrasena_temporal(self.ana, por=self.beto)
        self.client.logout()
        self.client.post("/entrar/", {"username": "ana", "password": CLAVE})
        self.assertRedirects(self.client.get("/"), "/cuenta/contrasena/", fetch_redirect_response=False)
        self.assertContains(self.client.get("/cuenta/contrasena/"), "Tu contraseña es temporal")
        self._post()
        self.assertFalse(tiene_contrasena_temporal(self.ana))
        self.assertEqual(self.client.get("/").status_code, 200)


class TodoAHilos:
    def db_for_read(self, model, **hints):
        return "hilos"

    def db_for_write(self, model, **hints):
        return "hilos"

    def allow_relation(self, *args, **hints):
        return True


@skipUnless(_admite_hilos("hilos"), "La base «hilos» tiene que ser Postgres o SQLite en archivo para correr hilos.")
@override_settings(
    DATABASE_ROUTERS=["tests.test_web_cuenta.TodoAHilos"],
    PASSWORD_HASHERS=["django.contrib.auth.hashers.MD5PasswordHasher"],
)
class CarreraDeUsuarioTests(TransactionTestCase):
    """Dos cuentas que toman el mismo usuario a la vez: sin candado, las dos pasaban la revisión «ya existe» con
    mayúsculas distintas y quedaban «Nuevo» y «nuevo» (Postgres: candado consultivo; SQLite: IMMEDIATE)."""

    databases = {"hilos"}

    def test_solo_una_se_queda_con_el_usuario(self):
        a = User.objects.create_user("a1", password=CLAVE)
        b = User.objects.create_user("b1", password=CLAVE)
        barrera = threading.Barrier(2)
        errores = []

        def tomar(cuenta_, nombre):
            try:
                barrera.wait()
                cuenta.guardar_mis_datos(
                    cuenta_, nombre="X", apellidos="", correo="", usuario=nombre, contrasena_actual=CLAVE
                )
            except ValidationError as error:
                errores.append(error)
            finally:
                connections.close_all()

        hilos = [threading.Thread(target=tomar, args=(a, "Nuevo")), threading.Thread(target=tomar, args=(b, "nuevo"))]
        for hilo in hilos:
            hilo.start()
        for hilo in hilos:
            hilo.join()
        self.assertEqual(len(errores), 1)
        self.assertEqual(User.objects.filter(username__iexact="nuevo").count(), 1)


CONTRATO = {
    "web.cambiar_contrasena": ("configuracion", "cuenta.propia"),
    "web.guardar_mis_datos": ("configuracion", "cuenta.propia"),
}


class AccionesDeCuentaTests(Base):
    """Auditoría 2b: «Mi cuenta» iba directo al servicio (shortcut en vistas_cuenta) porque el registro de acciones no
    tenía un permiso de «cuenta propia». Ahora son acciones CUENTA_PROPIA y solo_personas."""

    def test_paridad_y_contrato(self):
        from pathlib import Path

        from djangom.acciones import paridad, registro
        from djangom.web import acciones as acciones_web
        from djangom.web import vistas_cuenta

        self.assertEqual(paridad.huecos(cuenta, acciones_web.SIN_ACCION), [])
        self.assertEqual(paridad.escrituras_directas(Path(vistas_cuenta.__file__), cuenta), [])
        propias = {a.nombre: (a.efecto.value, a.permiso) for a in registro.todas() if a.nombre.startswith("web.")}
        self.assertEqual(propias, CONTRATO)

    def test_cualquier_sesion_sin_rol_y_con_evento(self):
        from djangom import acciones
        from djangom.acciones.models import Evento

        hecho = acciones.ejecutar("web.guardar_mis_datos", self.ana, {**_datos(nombre="Anita")})
        self.assertEqual(hecho.salida["usuario"], "ana")
        self.ana.refresh_from_db()
        self.assertEqual(self.ana.first_name, "Anita")
        self.assertTrue(Evento.objects.filter(nombre="web.mis_datos_guardados").exists())
        datos = {"actual": CLAVE, "nueva": "otra-clave-larga-9", "repite": "otra-clave-larga-9"}
        acciones.ejecutar("web.cambiar_contrasena", self.ana, datos)
        self.ana.refresh_from_db()
        self.assertTrue(self.ana.check_password("otra-clave-larga-9"))
        self.assertNotIn("otra-clave-larga-9", str(acciones.ejecutar("web.guardar_mis_datos", self.ana, _datos())))

    def test_un_agente_no_cambia_el_acceso_de_la_persona(self):
        from djangom import acciones

        for via in ("mcp", "rest", "asistente"):
            with self.subTest(via), self.assertRaises(acciones.FueraDeAlcance):
                datos = {"actual": CLAVE, "nueva": "otra-clave-larga-9", "repite": "otra-clave-larga-9"}
                acciones.ejecutar("web.cambiar_contrasena", self.ana, datos, via=via)
        self.ana.refresh_from_db()
        self.assertTrue(self.ana.check_password(CLAVE))
        self.assertNotIn("web.guardar_mis_datos", [a.nombre for a in self._catalogo_de_agente()])

    def _catalogo_de_agente(self):
        from djangom import acciones, contexto

        with contexto.usar(via="mcp"):
            return acciones.catalogo(self.ana)

    def test_sin_sesion_o_inactiva_no(self):
        from django.contrib.auth.models import AnonymousUser

        from djangom import acciones

        self.ana.is_active = False
        for usuario in (AnonymousUser(), self.ana):
            with self.subTest(usuario), self.assertRaises(acciones.SinPermiso):
                acciones.ejecutar("web.guardar_mis_datos", usuario, _datos(nombre="X"))

    def test_cuenta_propia_no_abre_otras_acciones(self):
        """Una cuenta sin rol sigue sin poder lo que pide un permiso de módulo; y CUENTA_PROPIA no se declara suelto."""
        from django.core.exceptions import ImproperlyConfigured

        from djangom import acciones
        from djangom.acciones import CUENTA_PROPIA, Efecto, Entrada, accion, registro

        with self.assertRaises(acciones.SinPermiso):
            acciones.ejecutar("permisos.crear_usuario", self.ana, {"usuario": "x", "contrasena": "y"}, via="web")
        nombres = {a.nombre for a in acciones.catalogo(self.ana)}
        self.assertEqual({n for n in nombres if not n.startswith("web.")} & {"permisos.crear_usuario"}, set())

        class XIn(Entrada):
            id: int

        casos = {
            "sin solo_personas": {"permiso": CUENTA_PROPIA},
            "con modelo": {"permiso": CUENTA_PROPIA, "solo_personas": True, "modelo": User, "entrada": XIn},
            "calculado": {"permiso": lambda u, o, d: CUENTA_PROPIA, "solo_personas": True},
        }
        for caso, kwargs in casos.items():
            with self.subTest(caso), self.assertRaises(ImproperlyConfigured):
                accion("prueba.cuenta_suelta", efecto=Efecto.ESCRIBE, **kwargs)(lambda u, d: None)
            registro.quitar("prueba.cuenta_suelta")
