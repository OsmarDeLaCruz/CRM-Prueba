"""Catálogo: el menú de todo CRM (riel colapsado en escritorio y cajón en el teléfono): riel.css, riel.js, _riel.html.

Las pruebas de ratón, teclado y tableta táctil ya viven en tests/test_ui_navegador.py::RielTests y no se repiten aquí;
este módulo suma la página del catálogo, el movimiento a media transición, el movimiento reducido, el caso largo y el
cajón. La documentación en docs/componentes/riel.md.
"""

import os

from django.contrib.auth import get_user_model
from django.shortcuts import render
from django.test import TestCase, override_settings
from django.urls import include, path, reverse

from djangom.ui.menu import Entrada, Seccion, marcar_activa
from djangom.ui.models import Preferencia
from djangom.ui.preferencias import RIEL_FIJO, fijar_preferencia, preferencia, riel_fijo
from tests import ui_muestra_urls
from tests.componentes import Pagina
from tests.componentes.avisos import captura
from tests.navegador_util import congelar, movimiento_reducido, terminar
from tests.test_ui_navegador import ABIERTO, CERRADO, EN_EL_ICONO

try:
    from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
except ImportError:  # sin el extra «navegador» estas pruebas se saltan
    PlaywrightTimeoutError = TimeoutError

TITULO = "Riel y cajón"
RESUMEN = (
    "Menú colapsado a 72 px que se abre encima del contenido sin moverlo; en el teléfono, cajón desde la izquierda."
)

LARGO = "Conciliaciones bancarias pendientes de revisión"
MENU = [
    *ui_muestra_urls.SECCIONES,
    Seccion("Finanzas y contabilidad de sucursales", [Entrada(LARGO, "/conciliar/", "sheet")]),
]


def pagina(request):
    from types import SimpleNamespace

    # Con sesión de verdad, el botón de fijar el menú (guarda en Preferencia); sin ella, un usuario de muestra con el
    # nombre largo y sin botón (no hay a quién guardarle la preferencia).
    fijar = reverse("djangom_ui:fijar_riel") if request.user.is_authenticated else ""
    if not fijar:
        request.user = SimpleNamespace(
            pk=1,
            is_authenticated=True,
            get_full_name=lambda: "María Fernanda Ruiz Salgado de la Vega",
            get_username=lambda: "mf",
        )
    return render(
        request,
        "componentes/riel.html",
        {
            "titulo": TITULO,
            "resumen": RESUMEN,
            "menu": marcar_activa(MENU, "/muestra/riel/"),
            "pie": marcar_activa(ui_muestra_urls.PIE, request.path),
            "marca": ui_muestra_urls.Marca("AC", "Acme Comercial", "y Asociados", imagen=ui_muestra_urls.LOGO),
            "rol": "Dirección",
            "largo": LARGO,
            "fijar": fijar,
        },
    )


urlpatterns = [path("", pagina, name="riel")]
RAIZ = [path("ui/", include("djangom.ui.urls"))]

RIEL = """() => { const r = document.querySelector('.dm-riel'), c = getComputedStyle(r);
  return {clip: c.clipPath, duraciones: c.transitionDuration, retrasos: c.transitionDelay}; }"""
ALARGAR_RIEL = ".dm-riel { transition-duration: 60s !important; }"
CAJON = """() => { const c = document.querySelector('.dm-riel-cajon'), s = getComputedStyle(c);
  return {transform: s.transform, opacidad: +s.opacity, x: Math.round(c.getBoundingClientRect().x),
          main: Math.round(document.querySelector('main').getBoundingClientRect().x)}; }"""
ALARGAR_CAJON = ".dm-riel-cajon, .dm-riel-velo { transition-duration: 60s !important; }"


def cerrado(clip):
    return clip == CERRADO


class RielCatalogoTests(Pagina):
    """Lo del riel que RielTests no cubre: movimiento real (no solo reposo y destino), reducido, caso largo y cajón."""

    componente = "riel"

    def medidas(self, p):
        return (
            self.caja(".dm-riel li a", p),
            self.caja(".dm-riel", p),
            self.caja("main", p)["x"],
        )

    def test_movimiento_a_media_transicion(self):
        """Apertura alargada a 2 s: a media transición el recorte va entre cerrado y abierto, y ni el ícono, ni el
        riel, ni el contenido cambian de lugar o de ancho."""
        p = self.abrir_pagina()
        p.mouse.move(900, 400)
        p.wait_for_function(f"() => getComputedStyle(document.querySelector('.dm-riel')).clipPath === '{CERRADO}'")
        reposo = p.evaluate(RIEL)
        self.assertEqual(reposo["duraciones"].split(", ")[0], "0.22s")
        antes = self.medidas(p)
        p.add_style_tag(content=ALARGAR_RIEL)
        p.locator(".dm-riel li a").first.hover(position=EN_EL_ICONO)
        congelar(p, ".dm-riel")
        medio = p.evaluate(RIEL)["clip"]
        captura(p, "riel-abrir-medio.png")
        self.assertNotIn(medio, (CERRADO, ABIERTO), "no hubo transición intermedia")
        self.assertEqual(antes, self.medidas(p), "algo se movió o cambió de ancho al abrir")
        terminar(p)
        self.assertEqual(p.evaluate(RIEL)["clip"], ABIERTO)
        self.assertEqual(antes, self.medidas(p))

    def test_movimiento_reducido_conserva_la_pausa(self):
        """Defecto del 2026-11-17: con movimiento reducido el riel tenía `transition: none` y perdía también la pausa:
        cruzarlo con el ratón lo abría de golpe. Ahora el recorte cambia sin animarse, pero tras la misma pausa, y los
        rótulos se siguen fundiendo (opacidad, que no es movimiento)."""
        p = self.abrir_pagina()
        movimiento_reducido(p, "reduce")
        p.mouse.move(900, 400)
        p.wait_for_function(f"() => getComputedStyle(document.querySelector('.dm-riel')).clipPath === '{CERRADO}'")
        estilo = p.evaluate(RIEL)
        self.assertEqual(estilo["duraciones"], "0s")
        self.assertEqual(estilo["retrasos"], "0.18s, 0.18s")
        # El recorte pasa por una transición de duración 0 con su retraso (la pausa). Se pausa en cuanto nace y se
        # recorre su reloj a mano: justo antes del retraso sigue cerrado, en él abre. No depende de cuánto tarde el
        # runner entre el gesto y la medición (en CI lenta el retraso ya había vencido al leer).
        # `transitionrun` llega en el cuadro siguiente al hover; si ese cuadro cae después del retraso, la transición
        # ya terminó y no queda qué pausar. Para que eso no pase en un runner lento, la línea de tiempo del documento
        # corre a 1/20 mientras se atrapa (el retraso de 80 ms dura 1.6 s de reloj); si aun así se escapa, la prueba
        # falla diciendo por qué, no con un TypeError.
        cdp = p.context.new_cdp_session(p)
        cdp.send("Animation.enable")
        cdp.send("Animation.setPlaybackRate", {"playbackRate": 0.05})
        try:
            # Solo la primera transición de clip-path: una posterior no pisa la que se atrapó.
            p.evaluate(
                """() => { window.__recorte = null;
                  const riel = document.querySelector('.dm-riel');
                  riel.addEventListener('transitionrun', function atrapar(ev) {
                    if (ev.propertyName !== 'clip-path' || ev.target !== ev.currentTarget) return;
                    riel.removeEventListener('transitionrun', atrapar);
                    const a = ev.target.getAnimations().find((x) => x.transitionProperty === 'clip-path');
                    if (!a) { window.__recorte = 'tarde'; return; }
                    a.pause(); window.__recorte = a; }); }"""
            )
            icono = p.locator(".dm-riel li a").first
            icono.hover(position=EN_EL_ICONO)
            p.wait_for_function("() => window.__recorte")
        except PlaywrightTimeoutError:
            # Sin retraso, una transición de duración 0 no llega a nacer: el recorte cambia de golpe.
            self.fail("sin pausa: el recorte no hizo transición (¿retraso 0?), cruzar el riel lo abre de golpe")
        finally:
            cdp.send("Animation.setPlaybackRate", {"playbackRate": 1})
        self.assertNotEqual(
            p.evaluate("() => window.__recorte === 'tarde'"),
            True,
            "el runner tardó más que la pausa: la transición ya había terminado al atraparla, no se pudo medir",
        )
        retraso = p.evaluate("() => window.__recorte.effect.getTiming().delay")
        self.assertGreater(retraso, 0, "sin pausa: cruzar el riel lo abre de golpe")
        clip = "() => getComputedStyle(document.querySelector('.dm-riel')).clipPath"
        p.evaluate("(t) => { window.__recorte.currentTime = t; }", retraso - 1)
        self.assertEqual(p.evaluate(clip), CERRADO, "sin pausa: cruzar el riel lo abre de golpe")
        p.evaluate("(t) => { window.__recorte.currentTime = t; }", retraso)
        self.assertEqual(p.evaluate(clip), ABIERTO, "cumplida la pausa, el recorte no abrió")
        p.evaluate("() => window.__recorte.finish()")
        rotulo = p.locator(".dm-riel-rotulo").first.evaluate("(r) => getComputedStyle(r).transitionDuration")
        self.assertEqual(rotulo, "0.15s")

    def test_caso_largo_abierto_no_se_sale(self):
        p = self.abrir_pagina()
        p.keyboard.press("Tab")
        for _ in range(4):
            if p.evaluate("() => !!document.activeElement.closest('.dm-riel')"):
                break
            p.keyboard.press("Tab")
        p.wait_for_function(f"() => getComputedStyle(document.querySelector('.dm-riel')).clipPath === '{ABIERTO}'")
        largo = p.locator(".dm-riel a", has_text=LARGO)
        # Defecto del 2026-11-17: el rótulo largo seguía de largo y el borde del riel lo cortaba a media letra.
        for sel in (f".dm-riel a:has-text('{LARGO}') .dm-riel-rotulo", ".dm-riel-seccion-titulo >> nth=-1"):
            medida = p.locator(sel).evaluate(
                """(t) => { const r = t.getBoundingClientRect(), riel = t.closest('.dm-riel').getBoundingClientRect();
                return {der: Math.round(riel.right - r.right), sobra: t.scrollWidth - t.clientWidth,
                        puntos: getComputedStyle(t).textOverflow}; }"""
            )
            self.assertGreaterEqual(medida["der"], 0, (sel, medida))
            if medida["sobra"] > 0:
                self.assertEqual(medida["puntos"], "ellipsis", (sel, "se corta sin puntos suspensivos", medida))
        largo.wait_for()
        captura(p, "riel-largo-abierto.png")

    def test_rotulo_cortado_lleva_title_y_el_que_cabe_no(self):
        """Catálogo, Límites, 2026-11-26: el rótulo cortado con «…» no tenía title; con el ratón no se veía entero."""
        p = self.abrir_pagina()
        p.mouse.move(900, 400)
        largo = p.locator(".dm-riel-rotulo", has_text=LARGO)
        corto = p.locator(".dm-riel-rotulo").first
        self.assertIsNone(largo.get_attribute("title"), "con title antes de pasar el ratón")
        p.locator(".dm-riel li a", has_text=LARGO).hover(position=EN_EL_ICONO)
        p.wait_for_function(f"() => getComputedStyle(document.querySelector('.dm-riel')).clipPath === '{ABIERTO}'")
        largo.hover()
        self.assertEqual(largo.get_attribute("title"), LARGO)
        corto.evaluate("(r) => r.dispatchEvent(new MouseEvent('mouseover', {bubbles: true}))")
        self.assertIsNone(corto.get_attribute("title"), "un rótulo que cabe no lleva title")

    def test_cajon_toque_movimiento_y_esc(self):
        contexto = self.navegador.new_context(
            viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True, locale="es-MX"
        )
        try:
            p = contexto.new_page()
            p.on("pageerror", lambda error: self._error(f"pageerror: {error.message}"))
            p.goto(self.live_server_url + "/muestra/c/riel/")
            self.assertEqual(self.esperar_arranque(p), [])
            boton = p.locator("[data-dm-riel-boton]")
            self.assertGreaterEqual(boton.bounding_box()["height"], 44)
            reposo = p.evaluate(CAJON)
            p.add_style_tag(content=ALARGAR_CAJON)
            boton.tap()
            # Cada uno por su lado: con «body», la transición del velo resolvía la espera aunque el cajón no animara.
            congelar(p, ".dm-riel-cajon")
            congelar(p, ".dm-riel-velo")
            medio = p.evaluate(CAJON)
            captura(p, "riel-cajon-medio.png")
            self.assertTrue(reposo["x"] < medio["x"] < 0, (reposo, medio))
            self.assertEqual(medio["main"], reposo["main"], "el contenido se movió con el cajón")
            terminar(p)
            destino = p.evaluate(CAJON)
            self.assertEqual((destino["x"], destino["main"]), (0, reposo["main"]))
            self.assertEqual(boton.get_attribute("aria-expanded"), "true")
            self.assertTrue(p.evaluate("() => !!document.activeElement.closest('.dm-riel-cajon')"))
            # Toque en el velo cierra y el foco vuelve a «Menú».
            p.locator("[data-dm-riel-velo]").tap(position={"x": 370, "y": 400})
            p.wait_for_function("() => document.activeElement.matches('[data-dm-riel-boton]')")
            self.assertEqual(boton.get_attribute("aria-expanded"), "false")
        finally:
            contexto.close()

    def test_cajon_teclado_y_reducido(self):
        """Con movimiento reducido el cajón no se desliza: aparece fundiéndose en su lugar."""
        self.pagina.set_viewport_size({"width": 390, "height": 844})
        p = self.abrir_pagina()
        movimiento_reducido(p, "reduce")
        p.add_style_tag(content=ALARGAR_CAJON)
        # Precondición: el cajón cerrado ya tiene el estilo reducido (opacidad 0) y la transición alargada. Si el Enter
        # llega antes de ese recálculo, el cambio va de opacidad 1 a 1 y no hay transición que congelar (CI Linux).
        p.wait_for_function(
            """() => { const c = getComputedStyle(document.querySelector('.dm-riel-cajon'));
                       return c.opacity === '0' && c.transitionDuration.split(', ').includes('60s'); }"""
        )
        boton = p.locator("[data-dm-riel-boton]")
        boton.focus()
        p.keyboard.press("Enter")
        p.wait_for_function(
            "() => document.querySelector('[data-dm-riel-boton]').getAttribute('aria-expanded') === 'true'"
        )
        # Solo el cajón: con «body», la transición del velo bastaba para congelar aunque el cajón no animara.
        congelar(p, ".dm-riel-cajon")
        medio = p.evaluate(CAJON)
        self.assertEqual((medio["transform"], medio["x"]), ("none", 0), medio)
        self.assertTrue(0 < medio["opacidad"] < 1, medio)
        p.keyboard.press("Escape")
        p.wait_for_function("() => document.activeElement.matches('[data-dm-riel-boton]')")

    def test_capturas(self):
        if not os.environ.get("DJANGOM_CAPTURAS"):
            self.skipTest("capturas: DJANGOM_CAPTURAS=<carpeta>")
        self.assertEqual(len(self.capturas()), 3)
        self.assertEqual(
            len(
                self.capturas(
                    preparar=lambda p: (
                        p.locator("[data-dm-riel-boton]:visible").click() if p.viewport_size["width"] < 900 else None
                    )
                )
            ),
            3,
        )


BOTON = "form[data-dm-riel-fijar] button[name=fija]"
X_MAIN = "() => getComputedStyle(document.querySelector('.dm-cuerpo')).paddingLeft"


class RielFijoTests(Pagina):
    """Fijar o soltar el menú desde 1200 px (COEBSA, 2026-11-13): al instante, guardado por persona, sin parpadeo al
    recargar, por teclado, revierte si no se guarda y no sale donde el riel no puede quedar fijo."""

    componente = "riel"
    tolerar = (r"Failed to load resource", r"ERR_FAILED")

    def setUp(self):
        super().setUp()
        self.usuario = get_user_model().objects.create_user("fija", password="x")
        self.pagina.set_viewport_size({"width": 1280, "height": 900})

    def fijo(self, p):
        return p.evaluate("() => document.querySelector('.dm-riel').hasAttribute('data-dm-riel-fijo')")

    def test_sin_sesion_no_hay_boton(self):
        p = self.abrir_pagina()
        self.assertEqual(p.locator("form[data-dm-riel-fijar]").count(), 0)

    def test_fijar_soltar_y_recordar(self):
        p = self.abrir_pagina(usuario=self.usuario)
        boton = p.locator(BOTON)
        self.assertEqual((boton.get_attribute("aria-pressed"), self.fijo(p)), ("false", False))
        self.assertEqual(p.evaluate(X_MAIN), "72px")
        p.mouse.move(900, 400)
        with p.expect_response("**/ui/riel/fijar/") as resp:
            boton.click(position=EN_EL_ICONO)
        self.assertEqual(resp.value.json(), {"fijo": True})
        self.assertEqual((boton.get_attribute("aria-pressed"), self.fijo(p)), ("true", True))
        self.assertEqual(boton.get_attribute("title"), "Soltar el menú")
        p.mouse.move(900, 400)  # fuera del riel: sigue abierto y el contenido recorrido
        p.wait_for_timeout(500)
        self.assertEqual(p.evaluate("() => getComputedStyle(document.querySelector('.dm-riel')).clipPath"), "none")
        self.assertEqual(p.evaluate(X_MAIN), "240px")
        self.assertEqual(p.locator(".dm-riel-rotulo").first.evaluate("(r) => getComputedStyle(r).opacity"), "1")
        self.assertTrue(preferencia(self.usuario, RIEL_FIJO))
        # Al recargar ya sale fijo: lo pinta el servidor, sin esperar al JS.
        p.reload(wait_until="commit")
        p.wait_for_selector(".dm-riel[data-dm-riel-fijo]", state="attached")
        self.esperar_arranque(p)
        with p.expect_response("**/ui/riel/fijar/"):
            p.locator(BOTON).click(position=EN_EL_ICONO)
        p.mouse.move(900, 400)
        self.assertFalse(self.fijo(p))
        p.wait_for_function(
            f"() => getComputedStyle(document.querySelector('.dm-riel')).clipPath === '{CERRADO}'", timeout=3000
        )
        self.assertEqual(p.evaluate(X_MAIN), "72px")
        self.assertFalse(preferencia(self.usuario, RIEL_FIJO))

    def test_teclado(self):
        p = self.abrir_pagina(usuario=self.usuario)
        p.locator(BOTON).focus()
        with p.expect_response("**/ui/riel/fijar/"):
            p.keyboard.press("Enter")
        self.assertTrue(self.fijo(p))
        with p.expect_response("**/ui/riel/fijar/"):
            p.keyboard.press("Space")
        self.assertFalse(self.fijo(p))
        self.assertEqual(p.evaluate("() => document.activeElement.name"), "fija")

    def test_si_no_se_guarda_vuelve_y_avisa(self):
        p = self.abrir_pagina(usuario=self.usuario)
        p.route("**/ui/riel/fijar/", lambda ruta: ruta.abort())
        p.locator(BOTON).click(position=EN_EL_ICONO)
        p.locator(".dm-toast[data-tono=error]").wait_for()
        self.assertFalse(self.fijo(p))
        self.assertEqual(p.locator(BOTON).get_attribute("aria-pressed"), "false")
        self.assertIsNone(preferencia(self.usuario, RIEL_FIJO))

    @staticmethod
    def fija(ruta):
        """El valor de `fija` en el POST retenido (va como multipart: FormData)."""
        return ruta.request.post_data.split('name="fija"\r\n\r\n', 1)[1].split("\r\n", 1)[0]

    def esperar_que(self, condicion, ms=5000):
        for _ in range(ms // 20):
            if condicion():
                return True
            self.pagina.wait_for_timeout(20)
        return condicion()

    def test_dos_clics_rapidos_guardan_el_ultimo(self):
        """Consejo 0.14.0, 2026-11-25: dos clics rápidos mandaban dos POST en paralelo; si llegaban desordenados el
        servidor guardaba el penúltimo mientras la página mostraba el último. Ahora van en fila: el segundo no sale
        mientras el primero sigue en vuelo."""
        from tests.navegador_util import Retener

        p = self.abrir_pagina(usuario=self.usuario)
        retener = Retener(p, r"/ui/riel/fijar/$")
        p.locator(BOTON).click(position=EN_EL_ICONO)
        self.assertTrue(retener.esperar())
        p.locator(BOTON).click(position=EN_EL_ICONO)
        p.wait_for_timeout(300)
        self.assertFalse(self.fijo(p), "el segundo clic suelta el menú al instante")
        self.assertEqual(len(retener.retenidas), 1, "el segundo POST salió con el primero en vuelo")
        primero = retener.retenidas.pop()
        self.assertEqual(self.fija(primero), "1")
        primero.continue_()
        self.assertTrue(self.esperar_que(lambda: retener.retenidas), "el segundo POST no salió")
        self.assertEqual(self.fija(retener.retenidas[0]), "0")
        # La base (SQLite en memoria compartida con el servidor en vivo) se lee solo con la respuesta ya entregada:
        # sondearla mientras el servidor escribe da «table is locked».
        with p.expect_response("**/ui/riel/fijar/") as resp:
            retener.soltar()
        self.assertEqual(resp.value.json(), {"fijo": False})
        self.assertIs(preferencia(self.usuario, RIEL_FIJO), False)
        self.assertFalse(self.fijo(p))
        self.assertEqual(p.locator(BOTON).get_attribute("aria-pressed"), "false")

    def test_tres_clics_rapidos_el_intermedio_no_se_manda(self):
        """Consejo 0.14.0, 2026-11-25: con la fila, el clic intermedio ya no viaja; el último lleva su valor."""
        from tests.navegador_util import Retener

        p = self.abrir_pagina(usuario=self.usuario)
        retener = Retener(p, r"/ui/riel/fijar/$")
        p.locator(BOTON).click(position=EN_EL_ICONO)
        self.assertTrue(retener.esperar())
        p.locator(BOTON).click(position=EN_EL_ICONO)
        p.locator(BOTON).click(position=EN_EL_ICONO)
        p.wait_for_timeout(300)
        self.assertTrue(self.fijo(p))
        retener.retenidas.pop().continue_()
        self.assertTrue(self.esperar_que(lambda: retener.retenidas), "el último POST no salió")
        p.wait_for_timeout(300)
        self.assertEqual(len(retener.retenidas), 1, "el intermedio llegó al servidor")
        self.assertEqual(self.fija(retener.retenidas[0]), "1")
        with p.expect_response("**/ui/riel/fijar/") as resp:
            retener.soltar()
        self.assertEqual(resp.value.json(), {"fijo": True})
        self.assertIs(preferencia(self.usuario, RIEL_FIJO), True)
        self.assertTrue(self.fijo(p))
        self.assertEqual(p.locator(BOTON).get_attribute("aria-pressed"), "true")

    def test_angosto_no_hay_boton_ni_queda_fijo(self):
        fijar_preferencia(self.usuario, RIEL_FIJO, True)
        for ancho, x in ((1000, "72px"), (390, "0px")):
            self.pagina.set_viewport_size({"width": ancho, "height": 900})
            p = self.abrir_pagina(usuario=self.usuario)
            self.assertTrue(self.fijo(p))
            self.assertTrue(p.locator(BOTON).is_hidden(), ancho)
            self.assertEqual(p.evaluate(X_MAIN), x, ancho)

    def test_capturas(self):
        if not os.environ.get("DJANGOM_CAPTURAS"):
            self.skipTest("capturas: DJANGOM_CAPTURAS=<carpeta>")
        fijar_preferencia(self.usuario, RIEL_FIJO, True)
        self.entrar(self.usuario)
        self.assertEqual(len(self.capturas(sufijo="?fijo")), 3)


@override_settings(ROOT_URLCONF="tests.componentes_urls")
class FijarRielVistaTests(TestCase):
    def setUp(self):
        self.usuario = get_user_model().objects.create_user("fija", password="x")
        self.url = reverse("djangom_ui:fijar_riel")

    def test_sin_sesion_no_guarda(self):
        r = self.client.post(self.url, {"fija": "1"})
        self.assertEqual(r.status_code, 302)
        self.assertFalse(Preferencia.objects.exists())

    def test_sin_fija_no_fija(self):
        """Consejo 0.14.0, 2026-11-25: un POST sin `fija` se leía como fijar (`!= "0"`); riel.js manda "1" o "0"."""
        self.client.force_login(self.usuario)
        r = self.client.post(self.url, {}, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual(r.json(), {"fijo": False})
        self.assertFalse(riel_fijo(self.usuario))

    def test_sin_sesion_el_riel_no_trae_el_boton_de_fijar(self):
        """Consejo 0.14.0, 2026-11-25: con `fijar` y sin sesión salía el form «Menú fijo» (la vista pide login y
        mandaba al login) y se consultaba la preferencia de nadie."""
        from django.contrib.auth.models import AnonymousUser
        from django.template.loader import render_to_string
        from django.test import RequestFactory

        request = RequestFactory().get("/muestra/c/riel/")
        request.user = AnonymousUser()
        with self.settings(DJANGOM={"RIEL_FIJO": True}):
            html = render_to_string("djangom/ui/_riel.html", {"fijar": self.url, "menu": []}, request=request)
        self.assertIn("data-dm-riel", html)
        self.assertNotIn("data-dm-riel-fijar", html)
        self.assertNotIn("data-dm-riel-fijo", html)

    def test_fijo_del_contexto_no_se_cuela(self):
        """Consejo 0.14.0, 2026-11-25: `{% riel_fijo as fijo %}` usaba un nombre que el CRM puede tener en su contexto;
        un `fijo` verdadero de la plantilla padre pintaba data-dm-riel-fijo sin sesión."""
        from django.contrib.auth.models import AnonymousUser
        from django.template.loader import render_to_string
        from django.test import RequestFactory

        request = RequestFactory().get("/muestra/c/riel/")
        request.user = AnonymousUser()
        html = render_to_string("djangom/ui/_riel.html", {"fijar": self.url, "menu": [], "fijo": True}, request=request)
        self.assertNotIn("data-dm-riel-fijo", html)
        self.assertNotIn("data-dm-riel-fijar", html)

    def test_get_no_cambia_nada(self):
        self.client.force_login(self.usuario)
        self.assertEqual(self.client.get(self.url, {"fija": "1"}).status_code, 405)
        self.assertFalse(riel_fijo(self.usuario))

    def test_json_htmx_y_sin_js(self):
        self.client.force_login(self.usuario)
        r = self.client.post(self.url, {"fija": "1"}, HTTP_X_REQUESTED_WITH="XMLHttpRequest")
        self.assertEqual(r.json(), {"fijo": True})
        self.assertTrue(riel_fijo(self.usuario))
        r = self.client.post(self.url, {"fija": "0"}, HTTP_HX_REQUEST="true")
        self.assertEqual(r.status_code, 204)
        self.assertFalse(riel_fijo(self.usuario))
        r = self.client.post(self.url, {"fija": "1", "next": "/muestra/c/riel/"})
        self.assertRedirects(r, "/muestra/c/riel/", fetch_redirect_response=False)
        for destino in ("https://otro.sitio/x", "//otro.sitio/x"):
            r = self.client.post(self.url, {"fija": "1", "next": destino})
            self.assertRedirects(r, "/", fetch_redirect_response=False)

    def test_defecto_por_ajuste_y_por_persona(self):
        otra = get_user_model().objects.create_user("otra", password="x")
        with self.settings(DJANGOM={"RIEL_FIJO": True}):
            self.assertTrue(riel_fijo(self.usuario))
            fijar_preferencia(self.usuario, RIEL_FIJO, False)
            self.assertFalse(riel_fijo(self.usuario))
            self.assertTrue(riel_fijo(otra))
        self.assertFalse(riel_fijo(otra))

    def test_la_pagina_sale_fija_desde_el_servidor(self):
        self.client.force_login(self.usuario)
        r = self.client.get("/muestra/c/riel/")
        self.assertContains(r, 'aria-pressed="false"')
        self.assertNotContains(r, "data-dm-riel-fijo")
        fijar_preferencia(self.usuario, RIEL_FIJO, True)
        r = self.client.get("/muestra/c/riel/")
        self.assertContains(r, "data-dm-riel data-dm-riel-fijo")
        self.assertContains(r, 'value="0" aria-pressed="true" title="Soltar el menú"')
