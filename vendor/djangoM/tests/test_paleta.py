"""djangom.paleta: registro de fuentes, la vista de búsqueda, los templatetags, paleta.js como contrato y, en Chromium
con Playwright y DJANGOM_NAVEGADOR=1, abrir con ⌘K, filtrar, buscar en el servidor y ejecutar un data-dm-comando.

Origen: propuesta premium 2026-11-01 (fina), nivel 3 «velocidad»; referencia visual en la maqueta ⌘K aprobada.
"""

import re
import subprocess
from pathlib import Path
from unittest import mock, skipUnless

from django.contrib.auth import get_user_model
from django.template import Context, Template
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings

import djangom
from djangom import paleta, permisos
from djangom.paleta import _registro
from djangom.permisos import registro as registro_permisos
from djangom.pruebas.navegador import EnNavegador
from djangom.texto import buscar
from tests.app_prueba.models import Cuenta
from tests.test_ui_js import NODE

DIR = Path(djangom.__file__).parent / "paleta"
JS = DIR / "static/djangom/paleta/paleta.js"
CSS = (DIR / "static/djangom/paleta/paleta.css").read_text(encoding="utf-8")
PLANTILLAS = [DIR / "templates/djangom/paleta/paleta.html", DIR / "templates/djangom/paleta/disparador.html"]


class ConFuentesLimpias:
    """Cada prueba arranca sin fuentes y deja las que había."""

    def setUp(self):
        super().setUp()
        copia = dict(_registro._FUENTES)
        _registro._FUENTES.clear()
        self.addCleanup(lambda: (_registro._FUENTES.clear(), _registro._FUENTES.update(copia)))


def _cuentas(request, q):
    """Como una fuente real: búsqueda sin acentos de djangom.texto y corte al límite en la consulta."""
    for c in buscar(Cuenta.objects.order_by("nombre"), q, ["nombre"])[: paleta.limite()]:
        yield paleta.Resultado(c.nombre, f"/cuentas/{c.pk}/", detalle=c.telefono or None)


class RegistroTests(ConFuentesLimpias, SimpleTestCase):
    def test_registrar_con_funcion_y_como_decorador(self):
        paleta.registrar_fuente("b", "B", lambda r, q: [], orden=20)

        @paleta.registrar_fuente("a", "A", icono="shield", orden=10)
        def fuente_a(request, q):
            return []

        self.assertTrue(callable(fuente_a))  # el decorador devuelve la función, no None
        self.assertEqual([f.clave for f in paleta.fuentes()], ["a", "b"])
        self.assertEqual(paleta.fuentes()[0].icono, "shield")

    def test_a_igual_orden_manda_el_registro_y_reemplazar_conserva_la_clave(self):
        paleta.registrar_fuente("x", "X", lambda r, q: [])
        paleta.registrar_fuente("y", "Y", lambda r, q: [])
        paleta.registrar_fuente("x", "X nueva", lambda r, q: [])
        self.assertEqual([f.titulo for f in paleta.fuentes()], ["X nueva", "Y"])
        paleta.quitar_fuente("x")
        paleta.quitar_fuente("no-existe")
        self.assertEqual([f.clave for f in paleta.fuentes()], ["y"])

    def test_ajustes(self):
        self.assertEqual((paleta.limite(), paleta.minimo()), (5, 2))
        with self.settings(DJANGOM={"PALETA_MAX_POR_FUENTE": 3, "PALETA_MIN_CARACTERES": 1}):
            self.assertEqual((paleta.limite(), paleta.minimo()), (3, 1))


@override_settings(ROOT_URLCONF="tests.paleta_urls")
class VistaTests(ConFuentesLimpias, TestCase):
    URL = "/paleta/buscar/"

    def setUp(self):
        super().setUp()
        self.ana = get_user_model().objects.create_user("ana")
        for i in range(8):
            Cuenta.objects.create(nombre=f"Ánfora {i}", telefono="33 1234 5678" if i == 0 else "")
        Cuenta.objects.create(nombre="Bruma")
        paleta.registrar_fuente("cuentas", "Cuentas", _cuentas, icono="building")

    def _json(self, q, **extra):
        self.client.force_login(self.ana)
        r = self.client.get(self.URL, {"q": q}, **extra)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r["Content-Type"], "application/json")
        return r.json()

    def test_sin_sesion_401_para_fetch_y_login_para_el_navegador(self):
        r = self.client.get(self.URL, {"q": "anf"}, HTTP_ACCEPT="application/json")
        self.assertEqual(r.status_code, 401)
        self.assertFalse(r.json()["ok"])
        self.assertEqual(self.client.get(self.URL, {"q": "anf"}).status_code, 302)

    def test_solo_get(self):
        self.client.force_login(self.ana)
        self.assertEqual(self.client.post(self.URL, {"q": "anf"}).status_code, 405)

    def test_menos_del_minimo_no_pregunta_a_las_fuentes(self):
        llamadas = []
        paleta.registrar_fuente("espia", "Espía", lambda r, q: llamadas.append(q) or [])
        self.assertEqual(self.client.get(self.URL).status_code, 302)
        self.assertEqual(self._json("a"), {"q": "a", "grupos": []})
        self.assertEqual(self._json("   "), {"q": "", "grupos": []})
        self.assertEqual(llamadas, [])
        self._json("an")
        self.assertEqual(llamadas, ["an"])

    def test_forma_del_json_y_limite_por_fuente(self):
        datos = self._json("  Ánfora   ")
        self.assertEqual(datos["q"], "Ánfora")
        (grupo,) = datos["grupos"]
        self.assertEqual((grupo["clave"], grupo["titulo"], grupo["icono"]), ("cuentas", "Cuentas", "building"))
        self.assertEqual(len(grupo["resultados"]), 5)
        primero = grupo["resultados"][0]
        self.assertEqual(primero["titulo"], "Ánfora 0")
        self.assertRegex(primero["url"], r"^/cuentas/\d+/$")
        self.assertEqual((primero["detalle"], primero["icono"]), ("33 1234 5678", "building"))
        self.assertEqual(grupo["resultados"][1]["detalle"], "")

    def test_el_limite_corta_aunque_la_fuente_no_lo_haga(self):
        vistas = []

        def sin_corte(request, q):
            for i in range(100):
                vistas.append(i)
                yield {"titulo": f"Fila {i}", "url": f"/filas/{i}/", "icono": "list"}

        paleta.registrar_fuente("filas", "Filas", sin_corte)
        with self.settings(DJANGOM={"PALETA_MAX_POR_FUENTE": 2}):
            grupos = self._json("fila")["grupos"]
        self.assertEqual([r["titulo"] for r in grupos[-1]["resultados"]], ["Fila 0", "Fila 1"])
        self.assertEqual(grupos[-1]["resultados"][0]["icono"], "list")
        self.assertEqual(len(vistas), 2)  # el generador no se recorre de más

    def test_una_fuente_que_falla_no_tumba_a_las_demas(self):
        def rota(request, q):
            raise RuntimeError("se cayó la base de la otra fuente")

        paleta.registrar_fuente("rota", "Rota", rota, orden=1)
        with self.assertLogs("djangom.paleta", "ERROR") as log:
            grupos = self._json("bruma")["grupos"]
        self.assertEqual([g["clave"] for g in grupos], ["cuentas"])
        self.assertIn("rota", log.output[0])

    def test_un_permiso_que_falla_no_tumba_a_las_demas(self):
        """Consejo 2026-11-01: el permiso de la fuente se revisaba fuera del try y un error daba 500 a todos."""
        paleta.registrar_fuente("mal_permiso", "Mal permiso", lambda r, q: [], orden=1, permiso="x.ver")
        with mock.patch(
            "djangom.paleta._registro._visible", side_effect=lambda f, u: f.clave != "mal_permiso" or 1 / 0
        ):
            with self.assertLogs("djangom.paleta", "ERROR"):
                grupos = self._json("bruma")["grupos"]
        self.assertEqual([g["clave"] for g in grupos], ["cuentas"])

    def test_sin_resultados_no_hay_grupo_y_se_respeta_el_orden(self):
        paleta.registrar_fuente("vacia", "Vacía", lambda r, q: [])
        paleta.registrar_fuente("antes", "Antes", lambda r, q: [paleta.Resultado("Uno", "/uno/")], orden=1)
        self.assertEqual([g["clave"] for g in self._json("bruma")["grupos"]], ["antes", "cuentas"])

    def test_urls_ajenas_o_con_javascript_no_salen(self):
        paleta.registrar_fuente(
            "mala",
            "Mala",
            lambda r, q: [
                paleta.Resultado("js", "javascript:alert(1)"),
                paleta.Resultado("ajena", "https://otro.example/x"),
                paleta.Resultado("vacía", ""),
                paleta.Resultado("propia", "/bien/"),
                paleta.Resultado("mismo host", "http://testserver/bien/"),
            ],
        )
        with self.assertLogs("djangom.paleta", "WARNING"):
            grupos = self._json("xx")["grupos"]
        self.assertEqual([r["titulo"] for r in grupos[0]["resultados"]], ["propia", "mismo host"])

    def test_la_fuente_recibe_el_request_para_filtrar_por_alcance(self):
        vistos = []
        paleta.registrar_fuente("quien", "Quién", lambda r, q: vistos.append(r.user.username) or [])
        self._json("bruma")
        self.assertEqual(vistos, ["ana"])

    def test_permiso_oculta_la_fuente_a_quien_no_tiene_el_modulo(self):
        self.addCleanup(registro_permisos.restaurar, registro_permisos.copia())
        permisos.registrar_modulo("cuentas", "Cuentas")
        permisos.registrar_rol("lectura", "Lectura", {"cuentas": "ver"})
        permisos.sincronizar()
        paleta.registrar_fuente("cuentas", "Cuentas", _cuentas, permiso="cuentas.ver")
        self.assertEqual(self._json("bruma")["grupos"], [])
        permisos.asignar_rol(self.ana, "lectura")
        self.assertEqual(len(self._json("bruma")["grupos"]), 1)

    def test_consulta_larga_se_corta(self):
        self.assertEqual(len(self._json("x" * 500)["q"]), 100)


class TemplatetagTests(ConFuentesLimpias, TestCase):
    MAC = "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/537.36"
    WINDOWS = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"

    def _pintar(self, texto, usuario=None, agente=MAC):
        request = RequestFactory().get("/", HTTP_USER_AGENT=agente)
        request.user = usuario or get_user_model()(username="anonimo")
        if usuario is None:
            from django.contrib.auth.models import AnonymousUser

            request.user = AnonymousUser()
        return Template("{% load djangom_paleta %}" + texto).render(Context({"request": request}))

    @override_settings(ROOT_URLCONF="tests.paleta_urls")
    def test_paleta_con_sesion_lleva_la_url_el_css_el_js_y_los_iconos_de_las_fuentes(self):
        paleta.registrar_fuente("cuentas", "Cuentas", _cuentas, icono="shield")
        usuario = get_user_model().objects.create_user("ana")
        html = self._pintar("{% paleta %}", usuario)
        self.assertIn('data-url-buscar="/paleta/buscar/"', html)
        self.assertIn('data-minimo="2"', html)
        self.assertIn('href="/static/djangom/paleta/paleta.css"', html)
        self.assertIn('<script src="/static/djangom/paleta/paleta.js" defer></script>', html)
        self.assertIn('role="combobox"', html)
        self.assertIn('role="listbox"', html)
        for icono in ("shield", "search", "chevron-right", "arrow-right"):
            self.assertIn(f'data-icono="{icono}"', html)
        self.assertNotIn('data-icono="building"', html)

    @override_settings(ROOT_URLCONF="tests.paleta_urls")
    def test_sin_sesion_no_hay_busqueda_en_el_servidor(self):
        self.assertIn('data-url-buscar=""', self._pintar("{% paleta %}"))

    def test_sin_las_urls_del_modulo_busca_solo_en_la_pagina(self):
        usuario = get_user_model().objects.create_user("ana")
        self.assertIn('data-url-buscar=""', self._pintar("{% paleta %}", usuario))

    def test_disparador_dice_cmd_en_mac_y_ctrl_en_lo_demas(self):
        mac = self._pintar("{% paleta_disparador %}")
        windows = self._pintar("{% paleta_disparador %}", agente=self.WINDOWS)
        self.assertIn("<kbd data-dm-paleta-mod>⌘</kbd>", mac)
        self.assertIn('aria-keyshortcuts="Meta+K"', mac)
        self.assertIn("<kbd data-dm-paleta-mod>Ctrl</kbd>", windows)
        self.assertIn('aria-keyshortcuts="Control+K"', windows)
        self.assertIn("Buscar o ejecutar…", mac)
        self.assertIn("Busca un cliente", self._pintar('{% paleta_disparador "Busca un cliente" %}'))
        self.assertIn('type="button"', mac)


def _partes(archivo: Path) -> tuple[str, str]:
    texto = archivo.read_text(encoding="utf-8")
    corte = texto.index("*/")
    return texto[:corte], texto[corte:]


class ContratoJsTests(SimpleTestCase):
    @skipUnless(NODE, "sin node")
    def test_node_check(self):
        resultado = subprocess.run([NODE, "--check", str(JS)], capture_output=True, text=True)
        self.assertEqual(resultado.returncode, 0, resultado.stderr)

    def test_guarda_de_carga_doble_antes_de_escuchar(self):
        texto = JS.read_text(encoding="utf-8")
        self.assertLess(texto.index("if (window.djangomPaleta) return;"), texto.index("addEventListener"))

    def test_archivos_de_menos_de_1000_lineas(self):
        for archivo in [JS, DIR / "static/djangom/paleta/paleta.css", *PLANTILLAS]:
            self.assertLess(archivo.read_text(encoding="utf-8").count("\n"), 1000, archivo.name)

    def test_atributos_documentados(self):
        comentario, codigo = _partes(JS)
        usados = set(re.findall(r"\[(data-[a-z-]+)", codigo))
        usados |= {"data-dm-paleta-" + n for n in re.findall(r'pieza\(d, "([a-z-]+)"\)', codigo)}
        camel = re.findall(r"\.dataset\.([a-zA-Z]+)", codigo)
        usados |= {"data-" + re.sub(r"([A-Z])", lambda m: "-" + m.group(1).lower(), c) for c in camel}
        usados -= {"data-dm-listo", "data-dm-paleta-lista", "data-indice"}  # internos: los pone el propio JS
        self.assertEqual(sorted(a for a in usados if a not in comentario), [])

    def test_la_plantilla_pone_lo_que_lee_el_js(self):
        plantilla = PLANTILLAS[0].read_text(encoding="utf-8")
        for atributo in (
            "data-dm-paleta ",
            "data-url-buscar",
            "data-minimo",
            "data-dm-paleta-campo",
            "data-dm-paleta-lista",
            "data-dm-paleta-vacio",
            "data-dm-paleta-anuncio",
            "data-dm-paleta-etiqueta",
            "data-dm-paleta-ayuda ",
            "data-dm-paleta-ayuda-lista",
            "data-dm-paleta-cerrar",
            "data-dm-paleta-iconos",
            'id="dm-paleta-lista"',
        ):
            self.assertIn(atributo, plantilla)
        disparador = PLANTILLAS[1].read_text(encoding="utf-8")
        self.assertIn("data-dm-paleta-abrir", disparador)
        self.assertIn("data-dm-paleta-mod", disparador)

    def test_css_cubre_las_clases_del_js_y_de_las_plantillas(self):
        _, codigo = _partes(JS)
        clases = set(re.findall(r'className = "([a-z-]+)"', codigo)) | set(
            re.findall(r'classList\.add\("([a-z-]+)"\)', codigo)
        )
        for plantilla in PLANTILLAS:
            for grupo in re.findall(r'class="([^"{]+)"', plantilla.read_text(encoding="utf-8")):
                clases |= set(grupo.split())
        self.assertEqual(sorted(c for c in clases if "." + c not in CSS), [])

    def test_csp_estricta_sin_inline(self):
        for plantilla in PLANTILLAS:
            texto = plantilla.read_text(encoding="utf-8")
            self.assertNotRegex(texto, r"<script(?![^>]*\ssrc=)", plantilla.name)
            self.assertNotRegex(texto, r"\s(style|on[a-z]+)=", plantilla.name)
        _, codigo = _partes(JS)
        for prohibido in ("innerHTML", "eval(", "new Function", ".style."):
            self.assertNotIn(prohibido, codigo)

    def test_sin_animacion_al_abrir_ni_al_cerrar(self):
        """Skill movimiento: lo que abre un atajo de teclado decenas de veces al día no se anima
        (docs/componentes/paleta.md, 2026-11-17). Sin animación, el movimiento reducido no tiene nada que quitar."""
        for prohibido in ("animation", "@keyframes", "transition"):
            self.assertNotIn(prohibido, CSS)
        self.assertNotIn("saliendo", _partes(JS)[1])

    def test_sin_marca(self):
        textos = [_partes(JS)[1], CSS] + [p.read_text(encoding="utf-8") for p in PLANTILLAS]
        for i, texto in enumerate(textos):
            for marca in ("fina", "fianza", "cimejal", "creativo", "versa"):
                self.assertNotRegex(texto.lower(), rf"\b{marca}\b", (i, marca))


@override_settings(ROOT_URLCONF="tests.paleta_urls", STATIC_URL="/estaticos/", LOGIN_URL="/entrar/")
class PaletaEnNavegadorTests(EnNavegador):
    ancho = 1300

    @classmethod
    def setUpClass(cls):
        copia = dict(_registro._FUENTES)
        cls.addClassCleanup(lambda: (_registro._FUENTES.clear(), _registro._FUENTES.update(copia)))
        _registro._FUENTES.clear()
        paleta.registrar_fuente("cuentas", "Cuentas", _cuentas, icono="building")
        super().setUpClass()

    def setUp(self):
        super().setUp()
        self.ana = get_user_model().objects.create_user("ana")
        Cuenta.objects.create(nombre="Ánfora Norte", telefono="33 1234 5678")
        Cuenta.objects.create(nombre="Bruma")

    def test_abrir_filtrar_buscar_y_ejecutar(self):
        p = self.abrir("/pagina/", self.ana)
        self.esperar_listo("dialog[data-dm-paleta]", "paleta/paleta")
        d = p.locator("dialog[data-dm-paleta]")
        campo = d.locator("[data-dm-paleta-campo]")
        origen = p.locator("#origen")

        def abierta():
            return d.evaluate("(d) => d.open")

        def esperar_abierta(si: bool):
            p.wait_for_function("(a) => document.querySelector('dialog[data-dm-paleta]').open === a", arg=si)

        def titulos():
            return d.locator(".dm-paleta-grupo-titulo").all_text_contents()

        def opciones():
            return d.locator("[role=option] .dm-paleta-titulo").all_text_contents()

        def activa():
            return d.locator('[role=option][aria-selected="true"] .dm-paleta-titulo').text_content()

        # Cuenta los clics del comando (el botón no hace nada por sí mismo).
        p.evaluate("() => { window.clicsNueva = 0; nueva.addEventListener('click', () => window.clicsNueva++); }")

        # ⌘K abre con el foco en el combobox; sin consulta, la página (sin lo deshabilitado ni lo oculto) e «Ir a».
        self.assertFalse(abierta())
        origen.focus()
        p.keyboard.press("Meta+k")
        esperar_abierta(True)
        p.wait_for_function("() => document.activeElement.matches('[data-dm-paleta-campo]')")
        combobox = [campo.get_attribute("role"), campo.get_attribute("aria-controls")]
        self.assertEqual(combobox, ["combobox", "dm-paleta-lista"])
        self.assertTrue(campo.get_attribute("aria-activedescendant"))
        self.assertEqual(titulos(), ["En esta página", "Ir a"])
        self.assertEqual(opciones(), ["Nueva cuenta", "Registrar prórroga", "Cuentas", "Avisos por aprobar", "Inicio"])
        self.assertIn("G C", " ".join(d.locator("[role=option] .dm-paleta-teclas kbd").all_text_contents()))

        # Difuso por palabras, resaltado.
        campo.fill("nva cta")
        self.assertEqual(opciones(), ["Nueva cuenta"])
        self.assertEqual("|".join(d.locator("[role=option] mark").all_text_contents()), "N|va|c|ta")

        # El servidor responde por fuente, sin acentos en la consulta.
        campo.fill("anf")
        grupo = d.locator("[role=group]").filter(has=p.locator(".dm-paleta-grupo-titulo", has_text="Cuentas"))
        grupo.wait_for()
        self.assertIn("Cuentas", titulos())
        servidor = grupo.locator("[role=option]").all_text_contents()
        self.assertEqual(len(servidor), 1)
        self.assertIn("Ánfora Norte", servidor[0])
        self.assertIn("33 1234 5678", servidor[0])

        # ↑ ↓ con aria-activedescendant; ↵ hace clic en el comando y cierra.
        campo.fill("cuenta")
        p.keyboard.press("ArrowDown")
        self.assertEqual(activa(), "Cuentas")
        p.keyboard.press("ArrowUp")
        self.assertEqual(activa(), "Nueva cuenta")
        self.assertEqual(
            campo.get_attribute("aria-activedescendant"), d.locator('[aria-selected="true"]').get_attribute("id")
        )
        p.keyboard.press("Enter")
        esperar_abierta(False)
        self.assertEqual(p.evaluate("() => window.clicsNueva"), 1)

        # Ctrl+K también; Esc cierra y devuelve el foco.
        origen.focus()
        p.keyboard.press("Control+k")
        esperar_abierta(True)
        p.keyboard.press("Escape")
        esperar_abierta(False)
        p.wait_for_function("() => document.activeElement === document.getElementById('origen')")

        # «/» abre fuera de un campo y no dentro; ⌘K alterna.
        p.evaluate("() => document.activeElement.blur()")
        p.keyboard.press("/")
        esperar_abierta(True)
        p.keyboard.press("Meta+k")
        esperar_abierta(False)
        texto = p.locator("#texto")
        texto.focus()
        p.keyboard.press("/")
        p.wait_for_timeout(100)
        self.assertFalse(abierta())
        self.assertEqual(texto.input_value(), "/")
        p.evaluate("() => document.activeElement.blur()")

        # g + c navega; «?» lista los atajos de la página.
        p.keyboard.press("g")
        p.keyboard.press("c")
        p.wait_for_function("() => location.hash === '#cuentas'")
        p.keyboard.press("?")
        ayuda = p.locator("dialog[data-dm-paleta-ayuda]")
        p.wait_for_function("() => document.querySelector('dialog[data-dm-paleta-ayuda]').open")
        filas = ayuda.locator("dd").all_text_contents()
        self.assertIn("Buscar o ejecutar", filas)
        self.assertIn("Avisos por aprobar", filas)
        self.assertIn("G luego C", ayuda.locator("dt").all_text_contents())
