"""Catálogo: periodo de djangom.periodo (selector `filtro.html` y barra `barra.html`): un mes específico, trimestre, año,
rango o un atajo de calendario; nunca una ventana que se mueve sola. Con su página y su prueba en Chromium.

Plantilla en tests/templates/componentes/periodo.html; documentación en docs/componentes/periodo.md.
El selector usa el prefijo «s» y la barra ninguno: los dos viven en la misma página sin pisarse.
"""

import os
import re
from datetime import date
from urllib.parse import parse_qs, urlparse

from django.shortcuts import render
from django.urls import path

from djangom.periodo import periodo_de
from tests.componentes import Pagina
from tests.navegador_util import congelar_reloj, constante_js

TITULO = "Periodo"
RESUMEN = "Mes específico, trimestre, año, rango o atajo de calendario, en selector de filtros o en barra con flechas."

HOY = date(2026, 11, 17)  # fijo: la flecha siguiente se apaga en noviembre de 2026 y las capturas no cambian


def pagina(request):
    contexto = {
        "titulo": TITULO,
        "resumen": RESUMEN,
        "selector": periodo_de(request.GET, HOY, prefijo="s"),
        "periodo": periodo_de(request.GET, HOY),
    }
    return render(request, "componentes/periodo.html", contexto)


urlpatterns = [path("", pagina, name="periodo")]

# Lo que la regla de la casa prohíbe: ventanas que se mueven solas.
VENTANA = re.compile(r"[úu]ltim|\b\d+\s*(d[ií]as|meses|semanas)\b|hace\s+\d", re.I)


def consulta(url: str) -> dict:
    return {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}


class PeriodoTests(Pagina):
    """Regla de calendario, envío del selector (tipo, mes, rango con pausa), barra (flechas, menú, teclado), aviso,
    teléfono y capturas. No se anima: no hay movimiento que verificar."""

    componente = "periodo"
    # Con is_mobile, Chromium ajusta el viewport al navegar y aborta la transición de vista entre páginas
    # (@view-transition de ui.css): error del emulador, intermitente; la navegación llega igual.
    tolerar = (r"Transition was aborted because of invalid state\. Viewport size changed",)

    def opciones(self, p):
        return p.eval_on_selector_all("[data-periodo-tipo] option", "(o) => o.map((x) => [x.value, x.textContent])")

    def test_regla_de_calendario_y_estados(self):
        p = self.abrir_pagina()
        estados = p.eval_on_selector_all("[data-estado]", "(s) => s.map((e) => e.dataset.estado)")
        for estado in ("selector", "barra", "deshabilitado", "error"):
            self.assertIn(estado, estados)
        opciones = self.opciones(p)
        self.assertEqual([v for v, _ in opciones][:4], ["mes", "trimestre", "anio", "rango"])
        textos = " ".join(t for _, t in opciones) + " " + p.locator(".dm-seg").text_content()
        self.assertIsNone(VENTANA.search(textos), f"una ventana móvil entre las opciones: {textos}")
        self.assertEqual(p.get_attribute("[data-periodo]", "data-actual"), "mes")
        # La flecha siguiente se apaga: diciembre de 2026 aún no empieza.
        siguiente = p.locator("[data-estado=barra] [data-periodo-siguiente]")
        self.assertEqual(siguiente.get_attribute("aria-disabled"), "true")
        self.assertEqual(p.locator("[data-estado=barra] .dm-periodo-actual b").text_content(), "Noviembre 2026")

    def test_selector_envia_al_cambiar_tipo_y_mes(self):
        p = self.abrir_pagina()
        with p.expect_navigation():
            p.select_option("[data-periodo-tipo]", "trimestre")
        self.assertEqual(consulta(p.url).get("s_periodo"), "trimestre")
        self.assertEqual(p.get_attribute("[data-periodo]", "data-actual"), "trimestre")
        with p.expect_navigation():
            p.select_option("[data-periodo] select[aria-label=Año]", "2025")
        self.assertEqual(consulta(p.url).get("s_anio"), "2025")
        with p.expect_navigation():
            p.select_option("[data-periodo-tipo]", "anio_pasado")
        self.assertEqual(consulta(p.url).get("s_periodo"), "anio_pasado")

    def test_rango_espera_fecha_valida_y_pausa(self):
        p = self.abrir_pagina()
        url = p.url
        pausa = constante_js("periodo/static/djangom/periodo/periodo.js", "PAUSA_RANGO_MS")
        congelar_reloj(p)
        p.select_option("[data-periodo-tipo]", "rango")
        # Reloj de la página adelantado más allá de la pausa: si Rango enviara solo, el timer ya habría disparado.
        p.clock.run_for(pausa + 300)
        self.assertEqual(p.evaluate("() => window.__envios"), 0, "elegir Rango no envía hasta cambiar una fecha")
        self.assertEqual(p.url, url)
        self.assertTrue(p.locator("[data-periodo] input[aria-label=Desde]").is_visible())
        # Fuera de [min, max] (año a medias): no se envía.
        p.evaluate(
            """() => { const f = document.querySelector('[data-periodo] input[aria-label=Desde]');
            f.value = '0002-03-01'; f.dispatchEvent(new Event('change', {bubbles: true})); }"""
        )
        p.clock.run_for(pausa + 300)
        self.assertEqual(p.evaluate("() => window.__envios"), 0, "una fecha fuera del rango permitido envió el filtro")
        self.assertEqual(p.url, url)
        p.fill("[data-periodo] input[aria-label=Desde]", "2026-03-01")
        p.clock.run_for(pausa - 1)
        self.assertEqual(p.evaluate("() => window.__envios"), 0, "la fecha se envió antes de la pausa")
        with p.expect_navigation():  # cumplida la pausa, el timer envía el formulario
            p.clock.run_for(1)
        p.wait_for_url("**s_desde=2026-03-01**")
        self.assertEqual(consulta(p.url).get("s_periodo"), "rango")

    def test_barra_flechas_menu_y_teclado(self):
        p = self.abrir_pagina()
        with p.expect_navigation():
            p.locator("[data-estado=barra] a[data-periodo-anterior]").click()
        self.assertEqual(p.locator("[data-estado=barra] .dm-periodo-actual b").text_content(), "Octubre 2026")
        self.assertEqual(p.locator("[data-estado=barra] a[data-periodo-siguiente]").count(), 1)
        # Teclado: Tab llega al summary del menú, Enter lo abre y el mes elegido navega.
        p.locator("[data-estado=barra] a[data-periodo-anterior]").focus()
        p.keyboard.press("Tab")
        self.assertTrue(p.evaluate("() => document.activeElement.matches('summary.dm-periodo-actual')"))
        p.keyboard.press("Enter")
        menu = p.locator("[data-estado=barra] .dm-periodo-menu-cuerpo")
        self.assertTrue(menu.is_visible())
        # Los meses que aún no empiezan no son enlace.
        self.assertGreater(menu.locator(".dm-off").count(), 0)
        with p.expect_navigation():
            menu.locator("a[aria-label*='Marzo 2026'], a[aria-label*='marzo 2026']").first.click()
        self.assertIn("Marzo", p.locator("[data-estado=barra] .dm-periodo-actual b").text_content())
        # Segmentado: cambia a trimestre y conserva los parámetros del selector.
        with p.expect_navigation():
            p.locator("[data-estado=barra] .dm-seg a", has_text="Trimestre").click()
        self.assertEqual(consulta(p.url).get("periodo"), "trimestre")

    def test_aviso_de_lo_ignorado(self):
        p = self.abrir_pagina("?periodo=mes&mes=99&anio=2026")
        aviso = p.locator("[data-estado=barra] .dm-periodo-aviso")
        self.assertEqual(aviso.get_attribute("role"), "status")
        self.assertIn("Se ignoró", aviso.text_content())

    def test_telefono_rango_no_se_sale(self):
        for ancho in (320, 390, 1200):
            self.pagina.set_viewport_size({"width": ancho, "height": 900})
            p = self.abrir_pagina("?periodo=rango&desde=2026-01-01&hasta=2026-03-31&s_periodo=rango")
            medida = p.evaluate(
                """() => ({pagina: document.documentElement.scrollWidth - innerWidth,
                flecha: document.querySelector('[data-estado=barra] [data-periodo-siguiente]').getBoundingClientRect().right
                  - innerWidth})"""
            )
            self.assertLessEqual(medida["pagina"], 0, (ancho, "la página se desborda a lo ancho"))
            self.assertLessEqual(medida["flecha"], 0, (ancho, "la flecha siguiente se sale"))

    def test_toque_en_el_menu(self):
        contexto = self.navegador.new_context(
            viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True, locale="es-MX"
        )
        try:
            p = contexto.new_page()
            p.on("pageerror", lambda error: self._error(f"pageerror: {error.message}"))
            p.goto(self.live_server_url + "/muestra/c/periodo/")
            self.assertEqual(self.esperar_arranque(p), [])
            p.locator("[data-estado=barra] summary.dm-periodo-actual").tap()
            self.assertTrue(p.locator("[data-estado=barra] .dm-periodo-menu-cuerpo").is_visible())
            with p.expect_navigation():
                p.locator("[data-estado=barra] a[data-periodo-anterior]").tap()
        finally:
            contexto.close()

    def test_menu_se_cierra_con_escape_y_fuera(self):
        """Catálogo, Límites, 2026-11-26: el <details> nativo no se cerraba con Escape ni al hacer clic fuera."""
        p = self.abrir_pagina()
        resumen = p.locator("[data-estado=barra] summary.dm-periodo-actual")
        menu = p.locator("[data-estado=barra] details.dm-periodo-menu")
        resumen.focus()
        p.keyboard.press("Enter")
        self.assertTrue(menu.evaluate("(d) => d.open"))
        p.keyboard.press("Escape")
        self.assertFalse(menu.evaluate("(d) => d.open"))
        self.assertTrue(p.evaluate("() => document.activeElement.matches('summary.dm-periodo-actual')"))
        # Fuera: un clic en el título de la página lo cierra; dentro del menú no.
        resumen.click()
        self.assertTrue(menu.evaluate("(d) => d.open"))
        p.locator("[data-estado=barra] .dm-periodo-menu-titulo").first.click()
        self.assertTrue(menu.evaluate("(d) => d.open"), "un clic dentro del menú no lo cierra")
        p.locator("h1").first.click()
        self.assertFalse(menu.evaluate("(d) => d.open"))

    def test_escape_con_dos_barras_cierra_el_menu_con_foco(self):
        """Revisión 0.15, 2026-11-26: Escape cerraba solo el primer menú abierto del documento (querySelector); con dos
        barras y el teclado en la segunda, quedaba abierta la segunda y el foco saltaba a la primera."""
        p = self.abrir_pagina()
        p.evaluate(
            """() => { const s = document.querySelector('[data-estado=barra]'), c = s.cloneNode(true);
            c.dataset.estado = 'barra-2'; s.after(c); }"""
        )
        menus = [p.locator(f"[data-estado={e}] details.dm-periodo-menu") for e in ("barra", "barra-2")]
        for menu in menus:  # con el teclado: abrir el segundo no cierra el primero
            menu.locator("summary").focus()
            p.keyboard.press("Enter")
        self.assertEqual([m.evaluate("(d) => d.open") for m in menus], [True, True])
        p.keyboard.press("Escape")
        self.assertEqual([m.evaluate("(d) => d.open") for m in menus], [False, False], "quedó un menú abierto")
        enfocado = p.evaluate("() => document.activeElement.closest('[data-estado]')?.dataset.estado")
        self.assertEqual(enfocado, "barra-2", "el foco no volvió al summary del menú que lo tenía")
        self.assertTrue(p.evaluate("() => document.activeElement.matches('summary.dm-periodo-actual')"))

    def test_toque_fuera_cierra_el_menu(self):
        contexto = self.navegador.new_context(
            viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True, locale="es-MX"
        )
        try:
            p = contexto.new_page()
            p.on("pageerror", lambda error: self._error(f"pageerror: {error.message}"))
            p.goto(self.live_server_url + "/muestra/c/periodo/")
            self.assertEqual(self.esperar_arranque(p), [])
            menu = p.locator("[data-estado=barra] details.dm-periodo-menu")
            p.locator("[data-estado=barra] summary.dm-periodo-actual").tap()
            self.assertTrue(menu.evaluate("(d) => d.open"))
            p.locator("h1").first.tap()
            self.assertFalse(menu.evaluate("(d) => d.open"))
        finally:
            contexto.close()

    def test_hover_solo_con_puntero_que_lo_tiene(self):
        """Catálogo, Límites, 2026-11-26: el hover de flechas, menú y segmentado quedaba pegado tras tocar."""
        contexto = self.navegador.new_context(
            viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True, locale="es-MX"
        )
        try:
            p = contexto.new_page()
            p.on("pageerror", lambda error: self._error(f"pageerror: {error.message}"))
            p.goto(self.live_server_url + "/muestra/c/periodo/")
            self.assertEqual(self.esperar_arranque(p), [])
            self.assertTrue(p.evaluate("() => matchMedia('(hover: none)').matches"))
            fondo = "(s) => getComputedStyle(document.querySelector(s)).backgroundColor"
            borde = "(s) => getComputedStyle(document.querySelector(s)).borderColor"
            sel = "[data-estado=barra] summary.dm-periodo-actual"
            antes = p.evaluate(fondo, sel)
            p.locator(sel).tap()
            p.locator("h1").first.tap()  # cierra el menú: lo que queda es solo el :hover pegado
            self.assertEqual(p.evaluate(fondo, sel), antes)
            flecha = "[data-estado=barra] a[data-periodo-anterior]"
            antes = p.evaluate(borde, flecha)
            p.locator(flecha).hover()
            self.assertEqual(p.evaluate(borde, flecha), antes)
            seg = "[data-estado=barra] .dm-seg a:not(.dm-on)"
            antes = p.evaluate(fondo, seg)
            p.locator(seg).first.hover()
            self.assertEqual(p.evaluate(fondo, seg), antes)
        finally:
            contexto.close()

    def test_hover_con_raton_sigue_funcionando(self):
        p = self.abrir_pagina()
        self.assertTrue(p.evaluate("() => matchMedia('(hover: hover)').matches"))
        flecha = "[data-estado=barra] a[data-periodo-anterior]"
        antes = p.evaluate("(s) => getComputedStyle(document.querySelector(s)).borderColor", flecha)
        p.locator(flecha).hover()
        self.assertNotEqual(p.evaluate("(s) => getComputedStyle(document.querySelector(s)).borderColor", flecha), antes)

    def test_hover_no_pisa_lo_activo(self):
        """Ronda 1 del revisor, 2026-11-26: el hover con ratón quitaba el fondo y la tinta a lo activo (.dm-on)."""
        p = self.abrir_pagina()
        p.locator("[data-estado=barra] summary.dm-periodo-actual").click()
        for selector in ("[data-estado=barra] .dm-seg a.dm-on", "[data-estado=barra] .dm-periodo-grid a.dm-on"):
            medir = (
                "(s) => { const e = getComputedStyle(document.querySelector(s)); return [e.backgroundColor, e.color]; }"
            )
            antes = p.evaluate(medir, selector)
            p.locator(selector).first.hover()
            self.assertEqual(p.evaluate(medir, selector), antes, (selector, "el hover pisó lo activo"))

    def test_capturas(self):
        if not os.environ.get("DJANGOM_CAPTURAS"):
            self.skipTest("capturas: DJANGOM_CAPTURAS=<carpeta>")
        self.assertEqual(len(self.capturas()), 3)
        self.assertEqual(len(self.capturas("?periodo=rango&desde=2026-01-01&s_periodo=rango")), 3)
