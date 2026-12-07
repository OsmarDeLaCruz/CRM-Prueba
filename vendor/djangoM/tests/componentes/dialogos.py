"""Catálogo: diálogos (`dialog.dm-dialogo`, dialogos.js) y confirmación (`data-confirmar`, `djangomUi.confirmar`).

Página con un diálogo con form, uno fijo, uno con error al abrir, confirmación normal y de peligro y el caso largo; la
documentación en docs/componentes/dialogos.md.
"""

import os

from django.shortcuts import render
from django.urls import path
from django.views.decorators.http import require_POST

from djangom.web.vistas import responder
from tests.componentes import Pagina
from tests.componentes.avisos import captura
from tests.navegador_util import movimiento_reducido

TITULO = "Diálogos"
RESUMEN = "Diálogo modal con foco atrapado y retorno de foco, y confirmación en un diálogo propio en vez de confirm()."

ESTADO = {"envios": 0}
LARGO = (
    "¿Cancelar la orden de compra OC-000987 de Comercializadora de Materiales del Bajío y Asociados con 419 partidas?"
)


def pagina(request):
    return render(request, "componentes/dialogos.html", {"titulo": TITULO, "resumen": RESUMEN, "largo": LARGO})


@require_POST
def enviar(request):
    ESTADO["envios"] += 1
    return responder(request, request.path, f"Envío n.º {ESTADO['envios']} recibido.")


urlpatterns = [path("", pagina, name="dialogos"), path("enviar/", enviar, name="dialogos_enviar")]

ESTILO = """(d) => { const c = getComputedStyle(d), r = d.getBoundingClientRect();
  return {opacidad: +c.opacity, transform: c.transform, centro: Math.round(r.x + r.width / 2), abierto: d.open}; }"""
ALARGAR = "dialog.dm-dialogo, dialog.dm-dialogo::backdrop { transition-duration: 2000ms !important; }"


class DialogosTests(Pagina):
    componente = "dialogos"

    def setUp(self):
        super().setUp()
        ESTADO["envios"] = 0

    def activo(self, p=None):
        return (p or self.pagina).evaluate("() => document.activeElement.dataset.caso || document.activeElement.id")

    def test_estados_presentes(self):
        p = self.abrir_pagina()
        estados = p.eval_on_selector_all("[data-estado]", "(s) => s.map((e) => e.dataset.estado)")
        for estado in ("reposo", "fijo", "error", "confirmar", "peligro", "largo"):
            self.assertIn(estado, estados)

    def test_teclado_foco_atrapado_esc_y_retorno(self):
        p = self.abrir_pagina()
        p.locator("[data-caso=abrir]").focus()
        p.keyboard.press("Enter")
        p.wait_for_function("() => document.getElementById('dlg-form').open")
        self.assertEqual(self.activo(), "nombre", "el foco no fue al primer campo")
        self.assertTrue(p.locator("#dlg-form").get_attribute("aria-labelledby"))
        # Tab da la vuelta dentro: nunca sale del diálogo.
        for _ in range(6):
            p.keyboard.press("Tab")
            self.assertTrue(p.evaluate("() => !!document.activeElement.closest('#dlg-form')"))
        p.keyboard.press("Shift+Tab")
        self.assertTrue(p.evaluate("() => !!document.activeElement.closest('#dlg-form')"))
        p.keyboard.press("Escape")
        p.wait_for_function("() => !document.getElementById('dlg-form').open")
        self.assertEqual(self.activo(), "abrir", "el foco no volvió a quien abrió")

    def test_reabierto_antes_de_su_close(self):
        """El close de un <dialog> llega en otra tarea: cerrar y reabrir seguidos (Esc y Enter) hacía que el close rezagado
        le borrara el abridor al diálogo ya abierto, y al cerrarlo el foco no volvía al botón que no lo tenía (Safari no
        enfoca un botón al pulsarlo; djangoM tablero, «Mover a…»)."""
        p = self.abrir_pagina()
        p.evaluate(
            """() => { const b = document.querySelector('[data-caso=abrir]'); const d = document.getElementById('dlg-form');
              document.activeElement.blur(); b.click(); d.close(); b.click(); }"""
        )
        p.wait_for_timeout(50)  # que corra el close rezagado
        self.assertTrue(p.evaluate("() => document.getElementById('dlg-form').open"))
        self.assertEqual(self.activo(), "nombre")
        p.keyboard.press("Escape")
        # El foco lo devuelve dialogos.js en el close, que llega después de open=false: se espera a eso y no al cierre.
        # Sin abridor nadie lo devuelve (el navegador lo deja en body) y la espera vence.
        p.wait_for_function("() => document.activeElement.dataset.caso === 'abrir'", timeout=2000)

    def test_raton_fondo_cierra_salvo_fijo(self):
        p = self.abrir_pagina()
        p.locator("[data-caso=abrir]").click()
        p.mouse.click(5, 5)
        p.wait_for_function("() => !document.getElementById('dlg-form').open")
        p.locator("[data-caso=abrir-fijo]").click()
        p.mouse.click(5, 5)
        p.wait_for_timeout(300)
        self.assertTrue(p.evaluate("() => document.getElementById('dlg-fijo').open"), "el fijo se cerró con el fondo")
        p.locator("#dlg-fijo [data-dm-cerrar]").click()
        p.wait_for_function("() => !document.getElementById('dlg-fijo').open")

    def test_error_al_abrir_enfoca_el_invalido(self):
        p = self.abrir_pagina()
        p.locator("[data-caso=abrir-error]").click()
        p.wait_for_function("() => document.getElementById('dlg-error').open")
        self.assertEqual(self.activo(), "rfc")

    def test_confirmar_volver_y_si(self):
        p = self.abrir_pagina()
        p.locator("[data-caso=confirmar]").click()
        dlg = p.locator("dialog.dm-confirmar")
        dlg.wait_for()
        self.assertEqual(dlg.get_attribute("role"), "alertdialog")
        self.assertEqual(p.evaluate("() => document.activeElement.textContent"), "Volver", "lo seguro no tiene el foco")
        p.keyboard.press("Escape")
        dlg.wait_for(state="detached")
        self.assertEqual(ESTADO["envios"], 0)
        p.locator("[data-caso=confirmar]").click()
        p.locator("dialog.dm-confirmar [data-dm-confirmar-si]").click()
        p.locator(".dm-toast").wait_for()
        self.assertEqual(ESTADO["envios"], 1)

    def test_caso_largo_no_desborda(self):
        for ancho in (320, 390, 1200):
            self.pagina.set_viewport_size({"width": ancho, "height": 700})
            p = self.abrir_pagina()
            for abrir, sel in (
                ("[data-caso=peligro]", "dialog.dm-confirmar"),
                ("[data-caso=abrir-largo]", "#dlg-largo"),
            ):
                p.locator(abrir).click()
                p.locator(sel).wait_for()
                medida = p.locator(sel).evaluate(
                    """(d) => { const r = d.getBoundingClientRect();
                    return {izq: r.left, der: innerWidth - r.right, abajo: innerHeight - r.bottom,
                            sobra: d.scrollWidth - d.clientWidth}; }"""
                )
                self.assertGreaterEqual(min(medida["izq"], medida["der"]), 11.5, (ancho, sel, medida))
                self.assertGreaterEqual(medida["abajo"], 11.5, (ancho, sel, medida))
                self.assertLessEqual(medida["sobra"], 0, (ancho, sel, medida))
                p.keyboard.press("Escape")
                p.wait_for_function("(s) => !document.querySelector(s) || !document.querySelector(s).open", arg=sel)

    def test_movimiento_a_media_transicion(self):
        """Apertura y cierre alargados a 2 s: a media transición opacidad y escala van entre su reposo y su destino, y
        el centro del diálogo no se mueve (escala desde el centro)."""
        p = self.abrir_pagina()
        p.locator("[data-caso=abrir]").click()
        p.wait_for_timeout(400)
        destino = p.locator("#dlg-form").evaluate(ESTILO)
        self.assertEqual((destino["opacidad"], destino["transform"]), (1, "none"))
        p.keyboard.press("Escape")
        p.wait_for_timeout(400)
        p.add_style_tag(content=ALARGAR)
        p.locator("[data-caso=abrir]").click()
        p.wait_for_timeout(300)
        medio = p.locator("#dlg-form").evaluate(ESTILO)
        captura(p, "dialogos-abrir-medio.png")
        self.assertTrue(0 < medio["opacidad"] < 1, medio)
        escala = float(medio["transform"].split("(")[1].split(",")[0])
        self.assertTrue(0.96 < escala < 1, medio)
        self.assertEqual(medio["centro"], destino["centro"], "el diálogo se movió de lado al crecer")
        p.wait_for_timeout(2000)
        p.keyboard.press("Escape")
        p.wait_for_timeout(300)
        saliendo = p.locator("#dlg-form").evaluate(ESTILO)
        captura(p, "dialogos-cerrar-medio.png")
        self.assertFalse(saliendo["abierto"])
        self.assertTrue(0 < saliendo["opacidad"] < 1, "al cerrar no se desvanece (sale de golpe)")

    def test_movimiento_reducido(self):
        """Con movimiento reducido solo se funde: sin escala, aunque la transición se alargue."""
        p = self.abrir_pagina()
        movimiento_reducido(p, "reduce")
        p.add_style_tag(content=ALARGAR)
        p.locator("[data-caso=abrir]").click()
        p.wait_for_timeout(300)
        medio = p.locator("#dlg-form").evaluate(ESTILO)
        self.assertTrue(0 < medio["opacidad"] < 1, medio)
        self.assertEqual(medio["transform"], "none")

    def test_toque(self):
        contexto = self.navegador.new_context(
            viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True, locale="es-MX"
        )
        try:
            p = contexto.new_page()
            p.on("pageerror", lambda error: self._error(f"pageerror: {error.message}"))
            p.goto(self.live_server_url + "/muestra/c/dialogos/")
            self.assertEqual(self.esperar_arranque(p), [])
            p.locator("[data-caso=confirmar]").tap()
            p.locator("dialog.dm-confirmar [data-dm-confirmar-si]").tap()
            p.locator(".dm-toast").wait_for()
            self.assertEqual(ESTADO["envios"], 1)
        finally:
            contexto.close()

    def test_capturas(self):
        if not os.environ.get("DJANGOM_CAPTURAS"):
            self.skipTest("capturas: DJANGOM_CAPTURAS=<carpeta>")
        hechas = self.capturas(preparar=lambda p: p.locator("[data-caso=abrir]").click())
        self.assertEqual(len(hechas), 3)
