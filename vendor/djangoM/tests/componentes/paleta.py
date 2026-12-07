"""Catálogo: la paleta de comandos ⌘K (djangom.paleta), montada con sus rutas de búsqueda.

El recorrido completo (filtrar, buscar en el servidor, flechas, ejecutar, atajos) ya vive en
tests/test_paleta.py::PaletaEnNavegadorTests y no se repite; aquí van la página, abrir con ratón, teclado y toque, que
no se anime (ni con movimiento reducido), el vacío, el caso largo y las capturas. Documentación en
docs/componentes/paleta.md.
"""

import os

from django.shortcuts import render
from django.urls import include, path

from tests.componentes import Pagina
from tests.componentes.avisos import captura
from tests.navegador_util import movimiento_reducido

TITULO = "Paleta ⌘K"
RESUMEN = "Buscar o ejecutar desde el teclado: comandos de la página, destinos del menú y resultados del servidor."

LARGO = "Generar el estado de cuenta consolidado de todas las sucursales del trimestre con 419 partidas"


def pagina(request):
    return render(request, "componentes/paleta.html", {"titulo": TITULO, "resumen": RESUMEN, "largo": LARGO})


urlpatterns = [path("", pagina, name="paleta"), path("paleta/", include("djangom.paleta.urls"))]

ESTADO = """() => { const d = document.querySelector('dialog[data-dm-paleta]'), c = getComputedStyle(d);
  return {abierta: d.open, opacidad: +c.opacity, transform: c.transform,
          animaciones: d.getAnimations().length, transiciones: c.transitionDuration}; }"""


class PaletaCatalogoTests(Pagina):
    componente = "paleta"

    def estado(self, p=None):
        return (p or self.pagina).evaluate(ESTADO)

    def assert_quieta(self, estado, abierta):
        self.assertEqual(estado["abierta"], abierta, estado)
        self.assertEqual((estado["animaciones"], estado["transiciones"]), (0, "0s"), estado)
        if abierta:
            self.assertEqual((estado["opacidad"], estado["transform"]), (1, "none"), estado)

    def test_raton_abre_y_cierra_en_seco(self):
        """Skill movimiento: se usa decenas de veces al día y se abre con el teclado; no se anima (2026-11-17)."""
        p = self.abrir_pagina()
        p.locator("[data-dm-paleta-abrir]").click()
        self.assert_quieta(self.estado(), True)  # en el mismo cuadro, sin esperar
        captura(p, "paleta-abierta.png")
        p.mouse.click(5, 5)  # fondo
        self.assert_quieta(self.estado(), False)

    def test_teclado_y_movimiento_reducido(self):
        """Con movimiento reducido no hay nada que quitar: abre y cierra igual, en seco."""
        p = self.abrir_pagina()
        for reducido in ("no-preference", "reduce"):
            movimiento_reducido(p, reducido)
            p.locator("#origen").focus()
            p.keyboard.press("Meta+k")
            self.assert_quieta(self.estado(), True)
            self.assertTrue(p.evaluate("() => document.activeElement.matches('[data-dm-paleta-campo]')"))
            p.keyboard.press("Escape")
            self.assert_quieta(self.estado(), False)
            self.assertEqual(p.evaluate("() => document.activeElement.id"), "origen", "el foco no volvió")

    def test_reabierta_antes_de_su_close(self):
        """El close de un <dialog> llega en otra tarea: con Esc, Ctrl+K y letras seguidas, el close rezagado cancelaba la
        búsqueda en el servidor de lo recién tecleado y la paleta se quedaba esperándola (djangoM tablero, «Mover a…»)."""
        from django.contrib.auth import get_user_model

        p = self.abrir_pagina(usuario=get_user_model().objects.create_user("ana", "ana@ejemplo.test", "x"))  # busca con sesión
        url = p.evaluate("() => document.querySelector('[data-dm-paleta]').dataset.urlBuscar")
        self.assertTrue(url)
        with p.expect_request(lambda r: url in r.url, timeout=10000) as pedida:
            p.evaluate(
                """() => { const b = document.querySelector('[data-dm-paleta-abrir]');
                  const d = document.querySelector('[data-dm-paleta]'); window.__cerro = false;
                  d.addEventListener('close', () => { window.__cerro = true; }, {once: true});
                  b.click(); d.close(); b.click();
                  const c = d.querySelector('[data-dm-paleta-campo]'); c.value = 'zq'; c.dispatchEvent(new Event('input')); }"""
            )
        # La petición salió (la búsqueda de lo tecleado no se canceló) y el close rezagado ya llegó: señal positiva
        # de que el momento peligroso pasó, sin esperar un tiempo fijo.
        p.wait_for_function("() => window.__cerro === true")
        self.assertTrue(pedida.value, "el close rezagado canceló la búsqueda de la paleta reabierta")
        self.assertTrue(self.estado()["abierta"])

    def test_vacio_y_caso_largo(self):
        for ancho in (320, 390, 1200):
            self.pagina.set_viewport_size({"width": ancho, "height": 800})
            p = self.abrir_pagina()
            p.locator("[data-dm-paleta-abrir]").click()
            campo = p.locator("[data-dm-paleta-campo]")
            campo.fill("zzzz")
            vacio = p.locator("[data-dm-paleta-vacio]")
            self.assertFalse(vacio.is_hidden())
            self.assertIn("Sin resultados", vacio.text_content())
            campo.fill("consolidado")
            opcion = p.locator("[role=option]").first
            self.assertIn("consolidado", opcion.text_content())
            medida = p.locator("dialog[data-dm-paleta]").evaluate(
                """(d) => { const r = d.getBoundingClientRect(), o = d.querySelector('[role=option]').getBoundingClientRect();
                return {izq: r.left, der: innerWidth - r.right, opcion: r.right - o.right, sobra: d.scrollWidth - d.clientWidth}; }"""
            )
            self.assertGreaterEqual(min(medida["izq"], medida["der"]), 8, (ancho, medida))  # no toca el borde
            self.assertGreaterEqual(medida["opcion"], 0, (ancho, medida))
            self.assertLessEqual(medida["sobra"], 0, (ancho, medida))

    def test_margen_a_320_px_igual_al_del_dialogo(self):
        """Catálogo, Límites, 2026-11-26: a 320 px la paleta dejaba 8 px por lado (el @media de 600 px pedía
        100vw - 16px) y el diálogo 12 px (100vw - 24px)."""
        self.pagina.set_viewport_size({"width": 320, "height": 800})
        p = self.abrir_pagina()
        p.locator("[data-dm-paleta-abrir]").click()
        caja = p.locator("dialog[data-dm-paleta]").evaluate(
            "(d) => { const r = d.getBoundingClientRect(); return {izq: r.left, der: innerWidth - r.right, arriba: r.top}; }"
        )
        self.assertEqual((caja["izq"], caja["der"]), (12, 12), caja)
        self.assertEqual(caja["arriba"], 12, caja)

    def test_toque_ejecuta(self):
        contexto = self.navegador.new_context(
            viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True, locale="es-MX"
        )
        try:
            p = contexto.new_page()
            p.on("pageerror", lambda error: self._error(f"pageerror: {error.message}"))
            p.goto(self.live_server_url + "/muestra/c/paleta/")
            self.assertEqual(self.esperar_arranque(p), [])
            p.evaluate("() => { window.clics = 0; nueva.addEventListener('click', () => window.clics++); }")
            p.locator("[data-dm-paleta-abrir]").tap()
            self.assert_quieta(self.estado(p), True)
            p.locator("[role=option]", has_text="Nueva cuenta").tap()
            self.assert_quieta(self.estado(p), False)
            self.assertEqual(p.evaluate("() => window.clics"), 1)
        finally:
            contexto.close()

    def test_capturas(self):
        if not os.environ.get("DJANGOM_CAPTURAS"):
            self.skipTest("capturas: DJANGOM_CAPTURAS=<carpeta>")
        hechas = self.capturas(preparar=lambda p: p.locator("[data-dm-paleta-abrir]").click())
        self.assertEqual(len(hechas), 3)
