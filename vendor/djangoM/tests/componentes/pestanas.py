"""Catálogo: pestañas de djangom.ui (`_pestanas.html`, `djangom.ui.pestanas.elegir`) y pestañas de vistas guardadas de
djangom.vistas (`_vistas.html`): navegación por enlaces, la actual con `aria-current`, cuenta y desborde en el teléfono
(la actual a la vista y degradado del lado con más). Con su página y su prueba en Chromium.

Plantilla en tests/templates/componentes/pestanas.html; documentación en docs/componentes/pestanas.md.
La barra de vistas se pinta con datos armados aquí (sin modelo ni usuario): lo que se prueba es su interfaz y su JS.
"""

import os
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

from django.shortcuts import render
from django.urls import path

from djangom.ui.pestanas import elegir
from tests.componentes import Pagina
from tests.navegador_util import movimiento_reducido

TITULO = "Pestañas y vistas guardadas"
RESUMEN = (
    "Pestañas como enlaces con la actual marcada y su cuenta; en el teléfono se desplazan con la actual a la vista."
)

OPCIONES = [
    ("datos", "Datos", None),
    ("contactos", "Contactos", 3),
    ("pedidos", "Pedidos", 424),
    ("cotizaciones", "Cotizaciones", 12),
    ("facturas", "Facturas y complementos de pago", 1250),
    ("documentos", "Documentos", 0),
    ("actividad", "Actividad", None),
]
VISTAS = [
    ("todas", "Todas", 1250, "predefinida"),
    ("mias", "Mis pendientes", 8, "predefinida"),
    ("vencidas", "Vencidas", 31, "predefinida"),
    ("occidente", "Clientes de Occidente con saldo vencido", 424, "propia"),
    ("equipo", "Seguimiento del equipo", 57, "compartida"),
    ("cerradas", "Cerradas este mes", 96, "predefinida"),
]


def barra_de_vistas(request):
    activa = request.GET.get("vista", "todas")
    pestanas = []
    for clave, nombre, cuenta, tipo in VISTAS:
        vista = SimpleNamespace(compartida=tipo != "predefinida", usuario="Ana")
        url = f"?vista={clave}"
        pestanas.append(
            SimpleNamespace(url=url, tipo=tipo, activa=clave == activa, nombre=nombre, cuenta=cuenta, vista=vista)
        )
    return SimpleNamespace(pestanas=pestanas, puede_guardar=False, propia=None)


def pagina(request):
    actual, pestanas = elegir(request, OPCIONES)
    contexto = {
        "titulo": TITULO,
        "resumen": RESUMEN,
        "actual": actual,
        "pestanas": pestanas,
        "barra": barra_de_vistas(request),
        "unica": elegir(request, [("datos", "Datos")])[1],
    }
    return render(request, "componentes/pestanas.html", contexto)


urlpatterns = [path("", pagina, name="pestanas")]

ESTILO = """(sel) => { const c = getComputedStyle(document.querySelector(sel));
  return {color: c.color, sombra: c.boxShadow, duraciones: c.transitionDuration, contorno: c.outlineStyle,
          desfase: c.outlineOffset, alto: c.height}; }"""
# La actual se ve entera; si es más ancha que la barra (el caso largo), la llena.
DENTRO = """(nav) => { const a = nav.querySelector('[aria-current=page]').getBoundingClientRect(),
  n = nav.getBoundingClientRect(), visible = Math.min(a.right, n.right) - Math.max(a.left, n.left);
  return visible >= Math.min(a.width, n.width) - 2; }"""
ALARGAR = ".dm-cuerpo .dm-pestanas a { transition-duration: 2000ms !important; }"


def consulta(url: str) -> dict:
    return {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}


class PestanasTests(Pagina):
    """Actual y cuenta, navegación que conserva parámetros, desborde con la actual a la vista (las dos barras),
    teclado, toque, caso largo, movimiento del hover y capturas."""

    componente = "pestanas"
    # Con is_mobile, Chromium ajusta el viewport al navegar y aborta la transición de vista entre páginas
    # (@view-transition de ui.css): error del emulador, intermitente; la navegación llega igual.
    tolerar = (r"Transition was aborted because of invalid state\. Viewport size changed",)

    def estilo(self, selector, pagina=None):
        return (pagina or self.pagina).evaluate(ESTILO, selector)

    def test_estados_actual_y_cuenta(self):
        p = self.abrir_pagina()
        estados = p.eval_on_selector_all("[data-estado]", "(s) => s.map((e) => e.dataset.estado)")
        for estado in ("pestanas", "vistas", "una", "largo"):
            self.assertIn(estado, estados)
        nav = p.locator("[data-estado=pestanas] .dm-pestanas")
        self.assertEqual(nav.locator("[aria-current=page]").text_content().strip(), "Datos")
        self.assertIsNone(nav.get_attribute("role"), "son navegación, no tablist")
        cuentas = nav.locator(".dm-cuenta").all_text_contents()
        self.assertEqual(cuentas, ["3", "424", "12", "1250", "0"], "None no pinta cuenta; 0 sí")
        actual, otra = (
            self.estilo("[data-estado=pestanas] [aria-current=page]"),
            self.estilo("[data-estado=pestanas] .dm-pestanas a:not([aria-current])"),
        )
        self.assertNotEqual(actual["sombra"], otra["sombra"], "la actual no lleva subrayado")
        self.assertGreaterEqual(float(actual["alto"].rstrip("px")), 44)

    def test_navega_y_conserva_los_demas_parametros(self):
        p = self.abrir_pagina("?periodo=mes&pagina=3")
        with p.expect_navigation():
            p.locator("[data-estado=pestanas] .dm-pestanas a", has_text="Pedidos").click()
        q = consulta(p.url)
        self.assertEqual((q.get("pestana"), q.get("periodo"), q.get("pagina")), ("pedidos", "mes", None))
        self.assertIn("Pedidos", p.locator("[data-estado=pestanas] [aria-current=page]").text_content())

    def test_desborde_en_el_telefono(self):
        self.pagina.set_viewport_size({"width": 390, "height": 844})
        # Pestaña del medio: centrada, deja pestañas fuera a ambos lados con cualquier fuente. «documentos» es la
        # penúltima y su centro roza el tope del desplazamiento: con Arial o Georgia ya no hay más a la derecha y
        # «inicio» es lo correcto (CI de 0.14.0).
        p = self.abrir_pagina("?pestana=cotizaciones&vista=occidente")
        nav = p.locator("[data-estado=pestanas] .dm-pestanas")
        vistas = p.locator("[data-dm-vistas]")
        for barra, atributo in ((nav, "data-dm-mas"), (vistas, "data-dm-mas")):
            self.assertTrue(barra.evaluate(DENTRO), f"la actual queda fuera de la vista ({atributo})")
            self.assertEqual(barra.get_attribute(atributo), "ambos")
        # Al desplazar hasta el final, el degradado queda solo al inicio.
        nav.evaluate("(n) => { n.scrollLeft = n.scrollWidth; }")
        p.wait_for_function(
            "() => document.querySelector('[data-estado=pestanas] .dm-pestanas').dataset.dmMas === 'inicio'"
        )
        vistas.evaluate("(n) => { n.scrollLeft = 0; }")
        p.wait_for_function("() => document.querySelector('[data-dm-vistas]').dataset.dmMas === 'fin'")
        # Ancho: sin desborde no hay degradado.
        p.set_viewport_size({"width": 1200, "height": 900})
        p.wait_for_function("() => !document.querySelector('[data-estado=pestanas] .dm-pestanas').dataset.dmMas")
        self.assertEqual(
            p.locator("[data-estado=pestanas] .dm-pestanas").evaluate("(n) => getComputedStyle(n).maskImage"), "none"
        )

    def test_una_sola_marca_de_desborde(self):
        """Catálogo, Límites, 2026-11-26: navegacion.js y vistas.js hacían lo mismo con dos vocabularios
        (data-dm-mas y data-desborde) y degradados de 40 y 48 px. Queda navegacion.js: las dos barras comparten
        atributo, función y ancho de degradado."""
        self.pagina.set_viewport_size({"width": 390, "height": 844})
        p = self.abrir_pagina("?pestana=cotizaciones&vista=occidente")
        self.assertEqual(p.locator("[data-desborde]").count(), 0)
        self.assertEqual(p.eval_on_selector_all("script[src*='vistas.js']", "(s) => s.length"), 0)
        mascara = p.evaluate(
            """() => [...document.querySelectorAll('.dm-pestanas, [data-dm-vistas]')]
              .map((n) => getComputedStyle(n).maskImage)"""
        )
        self.assertEqual(len(mascara), 3)
        for m in mascara[:2]:
            self.assertEqual(m.count("40px"), 2, "degradado de 40 px en los dos bordes")
            self.assertNotIn("48px", m)

    def test_nombre_de_vista_largo_se_corta_y_se_lee_el_principio(self):
        """Catálogo, Límites, 2026-11-26: una vista más ancha que la barra del teléfono quedaba centrada y cortada
        por los dos lados. Ahora ocupa la barra como mucho, corta con «…» y su title trae el nombre entero."""
        largo = "Clientes de Occidente con saldo vencido"
        for ancho in (320, 390, 1200):
            with self.subTest(ancho=ancho):
                self.pagina.set_viewport_size({"width": ancho, "height": 900})
                p = self.abrir_pagina("?pestana=datos&vista=occidente")
                m = p.evaluate(
                    """() => { const nav = document.querySelector('[data-dm-vistas]'),
                      a = nav.querySelector('[aria-current=page]'), n = a.querySelector('.dm-vistas-nombre'),
                      rn = nav.getBoundingClientRect(), ra = a.getBoundingClientRect(),
                      rt = n.getBoundingClientRect();
                      return {izq: ra.left - rn.left, der: rn.right - ra.right, ancho: ra.width,
                        barra: rn.width, scroll: nav.scrollLeft, titulo: a.title,
                        puntos: getComputedStyle(n).textOverflow, cortado: n.scrollWidth > n.clientWidth + 1,
                        nombre: rt.width, texto: n.textContent}; }"""
                )
                self.assertEqual(m["texto"], largo)
                self.assertIn(largo, m["titulo"])
                self.assertEqual(m["puntos"], "ellipsis")
                self.assertGreaterEqual(m["izq"], -1, "la vista se corta por la izquierda")
                self.assertGreaterEqual(m["der"], -1, ("la vista se corta por la derecha", m))
                self.assertLessEqual(m["ancho"], m["barra"] + 1)
                if ancho < 640:
                    self.assertTrue(m["cortado"], "a este ancho el nombre no cabe y debe cortarse con «…»")
                    self.assertLessEqual(abs(m["izq"]), 2, "la vista llena la barra: se lee desde el principio")
                else:
                    self.assertFalse(m["cortado"], "con espacio, el nombre va entero")

    def test_teclado_foco_hacia_adentro(self):
        p = self.abrir_pagina()
        p.locator("[data-caso=antes]").focus()
        p.keyboard.press("Tab")
        self.assertEqual(p.evaluate("() => document.activeElement.getAttribute('aria-current')"), "page")
        foco = self.estilo("[data-estado=pestanas] [aria-current=page]")
        self.assertEqual((foco["contorno"], foco["desfase"]), ("solid", "-2px"), "el anillo va hacia adentro")
        p.keyboard.press("Tab")
        with p.expect_navigation():
            p.keyboard.press("Enter")
        self.assertEqual(consulta(p.url).get("pestana"), "contactos")

    def test_toque_desplaza_y_navega(self):
        contexto = self.navegador.new_context(
            viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True, locale="es-MX"
        )
        try:
            p = contexto.new_page()
            p.on("pageerror", lambda error: self._error(f"pageerror: {error.message}"))
            p.goto(self.live_server_url + "/muestra/c/pestanas/")
            self.assertEqual(self.esperar_arranque(p), [])
            nav = p.locator("[data-estado=pestanas] .dm-pestanas")
            self.assertEqual(nav.get_attribute("data-dm-mas"), "fin")
            self.assertEqual(p.evaluate("() => document.documentElement.scrollWidth - innerWidth"), 0)
            with p.expect_navigation():
                nav.locator("a", has_text="Contactos").tap()
            self.assertEqual(consulta(p.url).get("pestana"), "contactos")
        finally:
            contexto.close()

    def test_caso_largo_no_se_sale(self):
        for ancho in (320, 390, 1200):
            self.pagina.set_viewport_size({"width": ancho, "height": 900})
            p = self.abrir_pagina("?pestana=facturas")
            medida = p.evaluate(
                """() => ({pagina: document.documentElement.scrollWidth - innerWidth,
                partida: [...document.querySelectorAll('.dm-pestanas a, .dm-vistas-pestanas a')]
                  .filter((a) => a.getBoundingClientRect().height > 50).length})"""
            )
            self.assertLessEqual(medida["pagina"], 0, (ancho, "la página se desborda a lo ancho"))
            self.assertEqual(medida["partida"], 0, (ancho, "una pestaña se partió en dos renglones"))

    def test_movimiento_del_hover_y_reducido(self):
        p = self.abrir_pagina()
        sel = "[data-estado=pestanas] .dm-pestanas a:not([aria-current])"
        reposo, antes = self.estilo(sel), self.caja(sel)
        self.assertEqual(reposo["duraciones"], "0.15s, 0.15s")
        alargado = p.add_style_tag(content=ALARGAR)
        p.hover(sel)
        p.wait_for_timeout(250)
        medio = self.estilo(sel)
        if os.environ.get("DJANGOM_CAPTURAS"):
            carpeta = os.path.join(os.environ["DJANGOM_CAPTURAS"], "componentes")
            os.makedirs(carpeta, exist_ok=True)
            p.locator("[data-estado=pestanas]").screenshot(path=os.path.join(carpeta, "pestanas-hover-medio.png"))
        p.wait_for_timeout(2000)
        destino = self.estilo(sel)
        self.assertNotIn(medio["color"], (reposo["color"], destino["color"]), "no hubo transición intermedia")
        self.assertEqual(antes, self.caja(sel), "el hover movió la pestaña")
        alargado.evaluate("(e) => e.remove()")
        movimiento_reducido(p, "reduce")
        self.assertEqual(self.estilo(sel)["duraciones"], "0s")

    def test_capturas(self):
        if not os.environ.get("DJANGOM_CAPTURAS"):
            self.skipTest("capturas: DJANGOM_CAPTURAS=<carpeta>")
        self.assertEqual(len(self.capturas("?pestana=documentos&vista=occidente")), 3)
