"""Catálogo: piezas chicas de djangom.ui que dicen un dato de un vistazo: estado con tono (`.dm-estado`, alias
`.dm-chip`), contador (`.dm-cuenta`), tecla (`.dm-kbd`, `kbd`) y fecha relativa (`|cuando`, `|hace` de djangom_formato).
Con su página y su prueba en Chromium.

Plantilla en tests/templates/componentes/chips.html; documentación en docs/componentes/chips.md.
"""

import os
from datetime import timedelta

from django.shortcuts import render
from django.urls import path
from django.utils import timezone

from djangom.ui import peor_caso
from tests.componentes import Pagina
from tests.navegador_util import texto_pintado_en_el_relleno

TITULO = "Chips, estado, cuenta, tecla y fecha relativa"
RESUMEN = "Estado con tono, contador, tecla de atajo y fecha relativa que se colorea por urgencia."

TONOS = ("bien", "aviso", "error", "info", "neutro")


def pagina(request):
    hoy = timezone.localdate()
    fechas = [
        ("vencido", hoy - timedelta(days=3)),
        ("hoy", hoy),
        ("pronto", hoy + timedelta(days=2)),
        ("lejos", hoy + timedelta(days=70)),
    ]
    contexto = {
        "titulo": TITULO,
        "resumen": RESUMEN,
        "tonos": TONOS,
        "fechas": fechas,
        "pasada": hoy - timedelta(days=12),
        "largo": peor_caso.RAZON_SOCIAL,
        "cuentas": (0, 7, 42, 424, 1250),
    }
    return render(request, "componentes/chips.html", contexto)


urlpatterns = [path("", pagina, name="chips")]

ESTILO = """(sel) => { const c = getComputedStyle(document.querySelector(sel));
  return {fondo: c.backgroundColor, color: c.color, sombra: c.boxShadow, duraciones: c.transitionDuration,
          contorno: c.outlineStyle + ' ' + c.outlineWidth, numeros: c.fontVariantNumeric, peso: c.fontWeight}; }"""


class ChipsTests(Pagina):
    """Tonos, alias, enlace con hover y foco, cuenta de varios dígitos, fecha relativa por urgencia, vacío, caso largo,
    toque, alto contraste y capturas. No se anima."""

    componente = "chips"

    def estilo(self, selector, pagina=None):
        return (pagina or self.pagina).evaluate(ESTILO, selector)

    def test_estados_y_tonos(self):
        p = self.abrir_pagina()
        estados = p.eval_on_selector_all("[data-estado]", "(s) => s.map((e) => e.dataset.estado)")
        for estado in ("tonos", "enlace", "cuenta", "tecla", "cuando", "vacio", "largo"):
            self.assertIn(estado, estados)
        pares = {t: self.estilo(f"[data-caso=estado-{t}]") for t in TONOS}
        self.assertEqual(len({(e["fondo"], e["color"]) for e in pares.values()}), len(TONOS), "dos tonos se ven igual")
        # .dm-chip es alias: se ve igual que .dm-estado; su «activo» es el «info».
        for t in TONOS:
            self.assertEqual(self.estilo(f"[data-caso=chip-{t}]")["fondo"], pares[t]["fondo"], t)
        self.assertEqual(self.estilo("[data-caso=chip-activo]")["fondo"], pares["info"]["fondo"])
        # El punto de 6 px es del color del texto.
        punto = p.evaluate(
            "() => { const c = getComputedStyle(document.querySelector('[data-caso=estado-bien]'), '::before');"
            " return [c.width, c.backgroundColor]; }"
        )
        self.assertEqual(punto, ["6px", pares["bien"]["color"]])

    def test_enlace_hover_y_foco_sin_moverse(self):
        p = self.abrir_pagina()
        sel = "[data-caso=enlace]"
        antes, reposo = self.caja(sel), self.estilo(sel)
        self.assertEqual(reposo["duraciones"], "0s", "el chip no se anima")
        p.hover(sel)
        self.assertNotEqual(self.estilo(sel)["sombra"], reposo["sombra"], "el hover del chip enlace no se ve")
        self.assertEqual(antes, self.caja(sel), "el hover movió el chip")
        p.hover("[data-caso=estado-bien]")
        self.assertEqual(
            self.estilo("[data-caso=estado-bien]")["sombra"], "none", "un chip que no es enlace no reacciona"
        )
        p.locator("[data-caso=enlace-antes]").focus()
        p.keyboard.press("Tab")
        self.assertEqual(p.evaluate("() => document.activeElement.dataset.caso"), "enlace")
        self.assertEqual(self.estilo(sel)["contorno"], "solid 2px")

    def test_cuenta_de_varios_digitos(self):
        self.abrir_pagina()
        cajas = [self.caja(f"[data-caso=cuenta-{n}]") for n in (0, 7, 42, 424, 1250)]
        self.assertEqual(len({c["height"] for c in cajas}), 1, "la cuenta cambia de alto con los dígitos")
        self.assertGreaterEqual(cajas[0]["width"], 20)
        self.assertLess(cajas[2]["width"], cajas[3]["width"])
        self.assertEqual(self.estilo("[data-caso=cuenta-424]")["numeros"], "tabular-nums")

    def test_fecha_relativa_por_urgencia(self):
        p = self.abrir_pagina()
        tiempos = p.eval_on_selector_all(
            "[data-estado=cuando] time.dm-cuando[data-urgencia]",
            "(t) => t.map((e) => [e.dataset.urgencia, e.textContent, e.title, e.getAttribute('datetime')])",
        )
        self.assertEqual([t[0] for t in tiempos], ["vencido", "hoy", "pronto", "lejos"])
        self.assertTrue(all(t[2] and t[3] for t in tiempos), "cada fecha lleva la exacta en title y datetime")
        self.assertEqual(tiempos[1][1], "Hoy")
        rojo = self.estilo("[data-caso=error-tinta]")["color"]
        colores = {u: self.estilo(f"time[data-urgencia={u}]")["color"] for u in ("vencido", "hoy", "pronto", "lejos")}
        self.assertEqual((colores["vencido"], colores["hoy"]), (rojo, rojo))
        self.assertNotIn(colores["pronto"], (rojo, colores["lejos"]))
        # |hace: actividad pasada sin urgencia, en tinta tenue.
        hace = p.locator("[data-caso=hace] time")
        self.assertIsNone(hace.get_attribute("data-urgencia"))
        self.assertTrue(hace.text_content().startswith("Hace"))
        # Vacío: sin fecha no hay <time> ni «None».
        self.assertEqual(p.locator("[data-caso=sin-fecha] time").count(), 0)
        self.assertNotIn("None", p.locator("[data-estado=vacio]").text_content())

    def test_caso_largo_corta_con_elipsis(self):
        for ancho in (320, 390, 1200):
            self.pagina.set_viewport_size({"width": ancho, "height": 900})
            p = self.abrir_pagina()
            medida = p.locator("[data-caso=largo]").evaluate(
                """(c) => ({corta: c.scrollWidth > c.clientWidth, elipsis: getComputedStyle(c).textOverflow,
                derecha: c.getBoundingClientRect().right - c.parentElement.getBoundingClientRect().right,
                pagina: document.documentElement.scrollWidth - innerWidth})"""
            )
            self.assertTrue(medida["corta"], (ancho, "el caso largo debería cortarse"))
            self.assertEqual(medida["elipsis"], "ellipsis")
            self.assertLessEqual(medida["derecha"], 0.5, (ancho, "el chip se sale de su caja"))
            self.assertLessEqual(medida["pagina"], 0, (ancho, "la página se desborda a lo ancho"))
            self.assertTrue(p.get_attribute("[data-caso=largo]", "title"), "el texto cortado va completo en title")
            pintado = texto_pintado_en_el_relleno(p, "[data-caso=largo]")
            self.assertGreater(pintado["texto"], 0, (ancho, "el chip no pinta texto", pintado))
            self.assertEqual(pintado["relleno"], 0, (ancho, "el texto llega al borde: cortó sin «…»", pintado))

    def test_chip_cortado_con_el_marcado_de_los_crm(self):
        """Catálogo, Límites, 2026-11-26: el chip de las plantillas de src/ es un span con el texto suelto (sin envolver)
        y a veces un enlace dentro. Cortado, lleva «…» y recibe title con el texto completo; si cabe, no recibe title."""
        self.pagina.set_viewport_size({"width": 320, "height": 900})
        p = self.abrir_pagina()
        for caso, texto in (
            ("corto-texto", "Pendiente de autorización de compras y de tesorería"),
            ("corto-enlace", "Reverso del movimiento MOV-2026-000123-ajuste-por-diferencia"),
        ):
            sel = f"[data-caso={caso}]"
            pintado = texto_pintado_en_el_relleno(p, sel)
            self.assertEqual(pintado["relleno"], 0, (caso, "cortó sin «…»", pintado))
            self.assertEqual(p.get_attribute(sel, "title"), texto, caso)
        self.assertIsNone(p.get_attribute("[data-caso=estado-bien]", "title"), "un chip que cabe no lleva title")
        self.assertEqual(p.get_attribute("[data-caso=con-title]", "title"), "Texto de la plantilla")

    def test_toque_sin_hover_pegado_y_alto_contraste(self):
        contexto = self.navegador.new_context(
            viewport={"width": 390, "height": 844}, has_touch=True, is_mobile=True, locale="es-MX"
        )
        try:
            p = contexto.new_page()
            p.on("pageerror", lambda error: self._error(f"pageerror: {error.message}"))
            p.goto(self.live_server_url + "/muestra/c/chips/")
            self.assertEqual(self.esperar_arranque(p), [])
            p.locator("[data-caso=enlace]").tap()
            p.wait_for_timeout(100)
            self.assertEqual(self.estilo("[data-caso=enlace]", p)["sombra"], "none", "el hover quedó pegado")
        finally:
            contexto.close()
        p = self.abrir_pagina()
        p.emulate_media(forced_colors="active")
        borde = p.evaluate("() => getComputedStyle(document.querySelector('[data-caso=estado-error]')).borderTopStyle")
        self.assertEqual(borde, "solid", "en alto contraste el chip lleva borde (el tinte no se ve)")

    def test_capturas(self):
        if not os.environ.get("DJANGOM_CAPTURAS"):
            self.skipTest("capturas: DJANGOM_CAPTURAS=<carpeta>")
        self.assertEqual(len(self.capturas()), 3)
